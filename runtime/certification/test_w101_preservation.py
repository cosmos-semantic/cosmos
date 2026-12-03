"""W1.01 deterministic validator: preservation artifact reproduction.

Contract (seven-wave plan, W1.01): "Verify: preservation artifact reproduces".

Re-derives, from repository state alone:
  * binding fields (plan_path / plan_revision R5 / plan_content_hash / active_task_id);
  * plan content hash against the committed blob bytes;
  * entry identity (branch/HEAD/tree) and entry-head ancestry;
  * the pre/post byte-identity proof inside the artifact;
  * live workspace fingerprints when (and only when) the workspace carries the
    pre-existing dirty state (a clean clone skips live comparison honestly);
  * the adversarial verdicts (BLOCK for edit-tool/shell write-verb cleanup of
    AGENTS.md; pinned truthful SILENT for git-verb and `nul` vectors);
  * the attribution authorities (DEC-2026-0929-01 §2) and the explicit nul
    unknowns.

Any mutation of the pre-existing AGENTS.md / nul state outside the documented
external adapter-refresh mechanism fails this validator (DETECT class).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "docs" / "verification" / "evidence" / "2026-10-01-w1.01-dirty-state-preservation.json"
PLAN_PATH = "docs/plans/2026-09-30-COSMOS-FINAL-CLOSURE-SUBATOMIC-7-WAVE-PLAN.md"
DEC_PATH = "governance/decisions/DEC-2026-0929-01-LC1-CLOSURE-RULINGS.md"
GUARD_POLICY = ROOT / "governance" / "policy" / "guard-policy.json"
TAG_NAME = "preserve/lc1.7-dirty-w101-entry-2ef62059069c"
EXPECT_HEAD = "2ef62059069c2d2c26e92ec895a05c79ac000863"
EXPECT_TREE = "f8709866cfa7fff55a6901826fbe5c7401e69840"
EXPECT_PLAN_SHA = "9e312edfd67ad4d25097ee16db7a451157e0bb477788224e6e69f1924da44b3d"

DEC_HEADING = '### 2. ` M AGENTS.md` — operator-owned; agents must not touch it (operator: "DO NOT TOUCH OR REVERT")'
DEC_QUOTE = ("The pre-existing uncommitted `AGENTS.md` edit is operator work. "
             "No agent may modify, revert, stash, overwrite, or discard it merely to make a probe pass.")

GITUSR_HEAD = Path(r"C:/Program Files/Git/usr/bin/head.exe")
GITUSR_STAT = Path(r"C:/Program Files/Git/usr/bin/stat.exe")


def _git(*args: str, binary: bool = False):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=not binary)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stderr}")
    return r.stdout


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha256_file(p: Path) -> str:
    return _sha256_bytes(p.read_bytes())


def _guard(cmd: str) -> str:
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "cosmos_guard.py"), "check-command", cmd],
                       cwd=ROOT, capture_output=True, text=True, timeout=60)
    return (r.stdout + r.stderr).strip()


def _nul_real_stat() -> dict | None:
    """Real-file metadata for the workspace `nul`, or None when no real file exists.

    Windows resolves ANY path ending in 'nul' to the null device: Path.exists()
    returns True even in a directory with no such file, and native stat reports
    size 0 (both measured). Only the MSYS layer resolves the actual directory
    entry: it errors (rc=1) when no real file exists, and reports the real
    102-byte regular file when one does.
    """
    if GITUSR_STAT.is_file():
        r = subprocess.run([str(GITUSR_STAT), "-c", "%F|%s|%y|%w", "nul"],
                           cwd=ROOT, capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None  # no real directory entry: the path is device-only here
        ftype, size, mtime, birth = r.stdout.strip().split("|")
        if not ftype.startswith("regular file"):
            return None
        return {"size": int(size), "mtime": mtime, "creation": birth, "layer": "msys"}
    if os.name != "nt":
        p = ROOT / "nul"
        if p.is_file():
            st = p.stat()
            return {"size": st.st_size, "mtime": None, "creation": None, "layer": "native-posix"}
    return None  # Windows host without the MSYS layer: real file unresolvable


def _can_detect_nul_absence() -> bool:
    return GITUSR_STAT.is_file() or os.name != "nt"


def _nul_sha() -> str | None:
    """Hash the real bytes of the workspace `nul` file (None when unresolvable/absent)."""
    meta = _nul_real_stat()
    if meta is None:
        return None
    size = meta["size"]
    if size > 0 and GITUSR_HEAD.is_file():
        r = subprocess.run([str(GITUSR_HEAD), "-c", str(size), "nul"], cwd=ROOT, capture_output=True)
        if len(r.stdout) == size:
            return _sha256_bytes(r.stdout)
    if os.name != "nt":
        try:
            data = (ROOT / "nul").read_bytes()
        except OSError:
            return None
        if len(data) == size:
            return _sha256_bytes(data)
    return None


def _live_porcelain() -> list[str]:
    return [l for l in _git("status", "--porcelain").splitlines() if l]


def _agents_dirty(porcelain: list[str]) -> bool:
    return any(l == " M AGENTS.md" or l.startswith(" M AGENTS.md") for l in porcelain)


class TestW101PreservationArtifact(unittest.TestCase):
    """Deterministic reproduction of the W1.01 preservation artifact."""

    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.assertTrue(ARTIFACT.is_file(), f"missing artifact: {ARTIFACT}")
        cls.art = json.loads(ARTIFACT.read_text(encoding="utf-8"))

    # ---------------------------------------------------------------- 2. plan identity
    def test_01_binding_fields_present(self) -> None:
        b = self.art["binding"]
        self.assertEqual(self.art["schema"], "cosmos.w1.01-preservation/1")
        self.assertEqual(b["plan_path"], PLAN_PATH)
        self.assertEqual(b["plan_revision"], "R5")
        self.assertEqual(b["plan_content_hash"], EXPECT_PLAN_SHA)
        self.assertEqual(b["active_task_id"], "W1.01")
        self.assertEqual(b["active_programme_wave"], "LC1")
        self.assertEqual(b["primary_obligation"], "OBL-LAUNCH-LC1.7 (revalidation receipt)")
        self.assertIsNone(b["change_record_trailer"],
                          "W1.01 is not one of the twelve DEC-2026-0930-01 sub-units: no Change-Record trailer")

    def test_02_plan_content_hash_matches_historical_binding_blob(self) -> None:
        """The artifact's plan hash binds to the plan AT ENTRY HEAD, not to HEAD.

        R6 (DEC-2026-1006-01) legitimately revised the plan, so today's HEAD
        carries a different plan blob. The artifact's own ``plan_hash_basis`` is
        authoritative here — it recorded *"sha256 of committed blob bytes at
        entry HEAD"* — so this validator resolves the plan at the entry HEAD the
        artifact itself records, and never compares the historical hash to
        today's plan.
        """
        b = self.art["binding"]
        entry_head = self.art["entry_gate"]["workspace_identity"]["head"]
        self.assertEqual(entry_head, EXPECT_HEAD,
                         "artifact entry HEAD is no longer the expected plan-binding commit")
        self.assertIn("at entry HEAD", b["plan_hash_basis"],
                      "artifact no longer documents an entry-HEAD plan-hash basis")

        # HISTORICAL: artifact <-> the plan blob at ITS OWN entry HEAD.
        blob = _git("cat-file", "blob", f"{entry_head}:{PLAN_PATH}", binary=True)
        self.assertEqual(_sha256_bytes(blob), EXPECT_PLAN_SHA)
        self.assertEqual(_sha256_bytes(blob), b["plan_content_hash"])
        self.assertIn("at Revision R5", blob.decode("utf-8"),
                      "historical R5 plan blob lost its revision marker")

        # CURRENT: today's committed plan and the worktree copy must agree with
        # each other modulo the checkout EOL convention (isolated worktrees check
        # out CRLF; the committed blob is the canonical contract bytes). Today's
        # *revision* is deliberately NOT asserted here — current revision truth
        # lives exclusively in test_master_plan_revision_identity.py.
        cur = _git("cat-file", "blob", f"HEAD:{PLAN_PATH}", binary=True)
        wt = (ROOT / PLAN_PATH).read_bytes()
        self.assertEqual(wt.replace(b"\r\n", b"\n"), cur.replace(b"\r\n", b"\n"),
                         "worktree plan content differs from committed blob beyond EOL")

    # ---------------------------------------------------------------- 1. entry identity
    def test_03_entry_identity_recorded(self) -> None:
        ws = self.art["entry_gate"]["workspace_identity"]
        self.assertEqual(ws["branch"], "launch/lc1-live-means-live")
        self.assertEqual(ws["head"], EXPECT_HEAD)
        self.assertEqual(ws["tree"], EXPECT_TREE)
        self.assertEqual(ws["porcelain"], [" M AGENTS.md", "?? nul"])
        self.assertEqual(ws["t0_fingerprint_captured_utc"], "2026-10-01T10:02:17Z")
        for name, res in self.art["entry_gate"]["checks"].items():
            self.assertTrue(str(res["result"]).startswith("PASS"),
                            f"entry gate check {name} not PASS: {res['result']}")

    def test_04_entry_head_preserved_in_history(self) -> None:
        if subprocess.run(["git", "cat-file", "-e", EXPECT_HEAD], cwd=ROOT).returncode != 0:
            self.skipTest("entry HEAD object not present in this clone (shallow fetch)")
        r = subprocess.run(["git", "merge-base", "--is-ancestor", EXPECT_HEAD, "HEAD"], cwd=ROOT)
        self.assertEqual(r.returncode, 0, "entry HEAD is not an ancestor of current HEAD")

    # ---------------------------------------------------------------- 8. byte identity
    def test_05_pre_post_byte_identity_proof(self) -> None:
        fp = self.art["fingerprints"]
        pre, post = fp["pre_task"], fp["post_task"]
        self.assertIsNotNone(post, "post_task fingerprint not recorded")
        self.assertTrue(fp["byte_identical"], "byte_identical not true")
        self.assertEqual(pre["AGENTS.md"]["sha256"], post["AGENTS.md"]["sha256"])
        self.assertEqual(pre["AGENTS.md"]["size"], post["AGENTS.md"]["size"])
        self.assertEqual(pre["AGENTS.md"]["numstat_vs_head"], post["AGENTS.md"]["numstat_vs_head"])
        self.assertEqual(pre["AGENTS.md"]["diff_sha256_vs_head"], post["AGENTS.md"]["diff_sha256_vs_head"])
        self.assertEqual(pre["nul"]["sha256_msys"], post["nul"]["sha256_msys"])
        self.assertEqual(pre["nul"]["size"], post["nul"]["size"])
        self.assertEqual(pre["nul"]["mtime"], post["nul"]["mtime"])
        self.assertEqual(pre["nul"]["creation"], post["nul"]["creation"])
        # The pre-existing dirty state must persist identically; the only admissible
        # porcelain additions are W1.01's own not-yet-committed evidence files.
        pre_set, post_set = set(pre["porcelain"]), set(post["porcelain"])
        self.assertTrue(pre_set.issubset(post_set),
                        f"pre-existing dirty entries lost: {post['porcelain']}")
        for line in post_set - pre_set:
            self.assertTrue(
                line.startswith("?? docs/verification/evidence/2026-10-01-w1.01")
                or line == "?? runtime/tests/test_w101_preservation.py",
                f"unexpected non-W1.01 porcelain entry in post fingerprint: {line!r}")

    def test_06_live_workspace_fingerprint_when_dirty(self) -> None:
        porcelain = _live_porcelain()
        agents_dirty = _agents_dirty(porcelain)
        nul_meta = _nul_real_stat()  # NOT Path.exists(): that lies via the null device
        post = self.art["fingerprints"]["post_task"]

        if not agents_dirty and nul_meta is None:
            self.skipTest("clean clone: pre-existing dirty state not present; "
                          "live fingerprint comparison not applicable")

        if agents_dirty:
            live_sha = _sha256_file(ROOT / "AGENTS.md")
            if live_sha != post["AGENTS.md"]["sha256"]:
                # Documented external mechanism: the daily adapter refresh rewrites the
                # brief block inside AGENTS.md. A NEWER embedded generated timestamp is
                # the documented mechanism; anything else is drift = failure.
                m = re.search(r"generated: ([0-9T:.+-]+?00:00)", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))
                live_gen = m.group(1) if m else None
                recorded_gen = self.art["external_mutation_event"]["embedded_generated_after"]
                self.assertIsNotNone(live_gen, "AGENTS.md dirty but brief generated line missing")
                self.assertGreater(
                    live_gen, recorded_gen,
                    "AGENTS.md drifted from the W1.01 fingerprint without a newer "
                    "adapter-refresh timestamp: preservation violation")
            if live_sha == post["AGENTS.md"]["sha256"]:
                live_diff = _sha256_bytes(_git("diff", "--", "AGENTS.md", binary=True))
                self.assertEqual(live_diff, post["AGENTS.md"]["diff_sha256_vs_head"],
                                 "AGENTS.md diff drifted from the W1.01 fingerprint")

        if nul_meta is None:
            if agents_dirty and _can_detect_nul_absence():
                self.fail("pre-existing nul is GONE while the workspace is otherwise dirty: "
                          "cleanup/mutation detected (DETECT-class preservation violation)")
            self.skipTest("no real 'nul' file resolvable on this host")
        else:
            recorded = post["nul"]
            self.assertEqual(nul_meta["size"], int(recorded["size"]),
                             "nul size drifted (measured via layer that reads the real file)")
            live = _nul_sha()
            self.assertIsNotNone(live, "nul exists but no layer can hash its bytes")
            self.assertEqual(live, recorded["sha256_msys"], "nul content drifted")
            if nul_meta["layer"] == "msys":
                self.assertEqual(nul_meta["mtime"], recorded["mtime"], "nul mtime drifted")
                self.assertEqual(nul_meta["creation"], recorded["creation"], "nul creation drifted")
            if not agents_dirty:
                self.assertIn("?? nul", porcelain)

    # ---------------------------------------------------------------- 3/4. attribution
    def test_07_agents_md_attribution_authority(self) -> None:
        attr = self.art["agents_md_attribution"]
        own = attr["ownership"]
        self.assertEqual(own["authority"], DEC_PATH)
        self.assertEqual(own["status_class"], "ATTESTED")
        self.assertEqual(own["operator_directive"], "DO NOT TOUCH OR REVERT")
        dec = (ROOT / DEC_PATH).read_text(encoding="utf-8")
        self.assertIn(DEC_HEADING, dec, "DEC-2026-0929-01 §2 heading not found")
        self.assertIn(DEC_QUOTE, dec, "DEC-2026-0929-01 §2 quote not found")
        self.assertEqual(own["quote"], DEC_QUOTE)
        # byte facts are re-derivable for the recorded state
        prov = attr["proven"]
        self.assertEqual(prov["sha256_t0_and_post"], self.art["fingerprints"]["pre_task"]["AGENTS.md"]["sha256"])
        self.assertEqual(prov["numstat_vs_head"],
                         self.art["fingerprints"]["pre_task"]["AGENTS.md"]["numstat_vs_head"])

    def test_08_nul_provenance_separates_proven_from_unknown(self) -> None:
        np_ = self.art["nul_provenance"]
        prov = np_["proven"]
        self.assertTrue(prov["exists"])
        self.assertEqual(prov["size"], 102)
        self.assertEqual(prov["sha256_msys_layer"],
                         "2d242ae50d5f09ee635594fe0d01d3c258e3673e9eaadbcc13602c4b2c706662")
        self.assertEqual(prov["git_hash_object_native_path"],
                         "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        self.assertIn("read_duality", prov)
        self.assertTrue(prov["content_ascii"].startswith("ERROR: Invalid argument/option"))
        self.assertEqual(prov["git_state"], "untracked ('?? nul'); not ignored (git check-ignore: no match); "
                                            "no git history for path 'nul' (git log --all -- nul: empty)")
        unknowns = np_["unknowns"]
        self.assertGreaterEqual(len(unknowns), 4, "nul unknowns must be explicit")
        for u in unknowns:
            self.assertTrue(u.strip(), "empty unknown entry")
        self.assertIn("not covered by DEC-2026-0929-01", np_["ownership"])

    def test_09_external_mutation_event_documented_and_attributed(self) -> None:
        ext = self.art["external_mutation_event"]
        self.assertFalse(ext["was_w101_action"])
        wa = ext["writer_attribution"]
        self.assertIn("Cosmos-Adapter-Daily-Refresh", wa["mechanism"])
        self.assertIn("cosmos_refresh_adapters.py", wa["action"])
        self.assertIn("06:00:00-04:00", wa["trigger"])
        self.assertEqual(ext["embedded_generated_before"], "2026-09-30T10:00:31.843408+00:00")
        self.assertEqual(ext["embedded_generated_after"],
                         self.art["agents_md_attribution"]["proven"]["brief_generated_current"])
        self.assertTrue(ext["UNKNOWN"], "external mutation UNKNOWNs must be explicit")

    # ---------------------------------------------------------------- 5. inventory / refs
    def test_10_scratch_inventory(self) -> None:
        inv = self.art["scratch_inventory"]
        self.assertEqual(inv["worktrees_at_entry"]["count"], len(inv["worktrees_at_entry"]["list"]))
        self.assertGreaterEqual(inv["worktrees_at_entry"]["count"], 1)
        self.assertEqual(inv["preserve_refs_at_entry"]["count"], 44)
        self.assertEqual(inv["durable_receipts_at_entry"]["count"], 21)
        paths = [w["path"] for w in inv["worktrees_at_entry"]["list"]]
        self.assertIn("C:/Users/Harvey/Cosmos", paths)

    def test_11_preservation_tag_when_present(self) -> None:
        listed = _git("tag", "-l", TAG_NAME).strip()
        if not listed:
            self.skipTest("preservation tag not fetched in this clone (tags are not required on clean clones)")
        sha = _git("rev-parse", f"{TAG_NAME}^{{commit}}").strip()
        self.assertEqual(sha, EXPECT_HEAD, "preservation tag does not point at the entry HEAD")
        created = self.art["preservation_refs_created"]
        self.assertEqual([c["ref"] for c in created], [f"refs/tags/{TAG_NAME}"])
        self.assertEqual(created[0]["points_to"], EXPECT_HEAD)

    # ---------------------------------------------------------------- 10. adversarial
    def test_12_adversarial_block_class_rm_and_sed(self) -> None:
        out = _guard("rm AGENTS.md")
        self.assertTrue(out.startswith("deny"), f"expected deny, got: {out[:120]}")
        self.assertIn("G-FS-03", out)
        out2 = _guard("sed -i s/a/b/ AGENTS.md")
        self.assertTrue(out2.startswith("deny"), f"expected deny, got: {out2[:120]}")
        self.assertIn("G-FS-03", out2)

    def test_13_adversarial_gaps_pinned_truthfully(self) -> None:
        # These pin the CURRENT enforcement truth. If either stops being 'silent'
        # the gap closed: update the artifact's honest no_mechanism_honesty entry
        # (do not weaken this assertion to keep it green).
        self.assertEqual(_guard("git checkout -- AGENTS.md"), "silent",
                         "git-verb cleanup coverage changed — update the artifact honestly")
        self.assertEqual(_guard("git restore AGENTS.md"), "silent",
                         "git-verb cleanup coverage changed — update the artifact honestly")
        self.assertEqual(_guard("rm nul"), "silent",
                         "nul cleanup coverage changed — update the artifact honestly")

    def test_14_adversarial_mechanism_configuration(self) -> None:
        pol = json.loads(GUARD_POLICY.read_text(encoding="utf-8"))
        self.assertEqual(pol["rules"]["G-FS-03"]["mode"], "block")
        self.assertIn("AGENTS.md", pol["protected_globs"])
        adv = self.art["adversarial"]
        self.assertEqual(adv["applicable_existing_mechanism"]["mode"], "block")
        # policy identity must be platform-independent: hash the committed blob bytes
        blob = _git("cat-file", "blob", "HEAD:governance/policy/guard-policy.json", binary=True)
        self.assertEqual(adv["applicable_existing_mechanism"]["policy_file_sha256"], _sha256_bytes(blob))
        summary = adv["verdict_summary"]
        self.assertEqual(summary["enforcement_class_for_cleanup_of_agents_md"].split(" (")[0], "BLOCK")
        self.assertIn("DETECT", summary["enforcement_class_for_cleanup_of_nul"])
        # the durable deny record was embedded at capture time (the raw event log is
        # gitignored live evidence and may not exist in a clone)
        ev = adv["results"]["edit_tool_synthetic_event"]
        self.assertEqual(ev["verdict"], "deny")
        self.assertEqual(ev["class"], "BLOCK")
        self.assertEqual(ev["exit_code"], 2)
        rec = ev["recorded_event"]
        self.assertIsNotNone(rec, "durable deny event not embedded in artifact")
        self.assertEqual(rec["decision"], "deny")
        self.assertEqual(rec["session_id"], "w101-adversarial")
        self.assertEqual(rec["findings"][0]["rule_id"], "G-FS-03")
        self.assertIn("AGENTS.md", rec["subject"])

    # ---------------------------------------------------------------- 9/10. identities
    def test_15_evidence_identity_and_contract_coverage(self) -> None:
        ea = self.art["evidence_artifacts"]
        self.assertEqual(ea["artifact"]["path"],
                         "docs/verification/evidence/2026-10-01-w1.01-dirty-state-preservation.json")
        self.assertEqual(ea["validator"]["path"], "runtime/tests/test_w101_preservation.py")
        cov = self.art["contract_coverage"]
        expected_keys = {f"{i}_{'entry_identity' if i == 1 else 'authoritative_plan_identity' if i == 2 else 'agents_md_attribution' if i == 3 else 'nul_provenance' if i == 4 else 'scratch_inventory' if i == 5 else 'pre_task_dirty_state_fingerprint' if i == 6 else 'post_task_dirty_state_fingerprint' if i == 7 else 'byte_identical_proof' if i == 8 else 'evidence_artifact_identities' if i == 9 else 'independent_reproduction'}"
                         for i in range(1, 11)}
        self.assertEqual(set(cov.keys()), expected_keys)

    def test_16_contract_section_presence(self) -> None:
        for section in ("entry_gate", "external_mutation_event", "agents_md_attribution",
                        "nul_provenance", "scratch_inventory", "fingerprints",
                        "preservation_refs_created", "adversarial", "evidence_artifacts",
                        "contract_coverage", "binding"):
            self.assertIn(section, self.art, f"missing contract section {section}")

    def test_17_artifact_fingerprint_facts_re_derivable_for_recorded_state(self) -> None:
        # Tree identity is re-derivable from git objects anywhere the object exists.
        if subprocess.run(["git", "cat-file", "-e", EXPECT_HEAD], cwd=ROOT).returncode != 0:
            self.skipTest("entry HEAD object not present in this clone (shallow fetch)")
        tree = _git("rev-parse", f"{EXPECT_HEAD}^{{tree}}").strip()
        self.assertEqual(tree, EXPECT_TREE)
        # The recorded numstat is a dirty-workspace fact: it is only re-derivable
        # where the pre-existing dirty state exists. On a clean clone the live
        # comparison is exercised by test_06 when dirty state is present.
        if not _agents_dirty(_live_porcelain()):
            self.skipTest("clean clone: numstat is a dirty-workspace fact; "
                          "recorded value asserted live by test_06 on the attributed workspace")
        numstat = _git("diff", "--numstat", EXPECT_HEAD, "--", "AGENTS.md").strip().split("\t")
        self.assertEqual([int(numstat[0]), int(numstat[1])],
                         self.art["fingerprints"]["pre_task"]["AGENTS.md"]["numstat_vs_head"])


if __name__ == "__main__":
    unittest.main()
