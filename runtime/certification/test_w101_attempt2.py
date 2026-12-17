"""W1.01 attempt-2 deterministic validator: fresh entry byte capture and preservation.

Contract (seven-wave plan, W1.01): "Verify: preservation artifact reproduces".

Attempt lineage: attempt 1 (ending 322c44a, PASS receipt chk-16955583a106929139c4)
was reclassified NOT PROVEN by operator ruling (external scheduled rewrite before
its T0 byte capture). This validator covers attempt 2 only, and independently
re-derives from repository state:

  * binding fields (plan_path / plan_revision R5 / plan_content_hash / active_task);
  * plan content hash against the committed blob bytes;
  * fresh entry identity (branch/HEAD/tree/porcelain) and entry gate checks;
  * preservation: the embedded base64 entry bytes decode to the exact recorded
    sha256/size of AGENTS.md and the real on-disk `nul`, and equal the live
    workspace bytes when (and only when) the workspace carries dirty state;
  * entry -> final identity (fingerprints pre == post, byte_identical, porcelain);
  * attempt-1 supersession record and attempt-1 evidence immutability pins;
  * R3a containment binding: embedded task XML before/after hashes, the single
    changed line, the health-only verification run facts, the truthful
    TEMPORARILY SUSPENDED / DEGRADED classification, and the LIVE task action
    still containing --health-only (the prevention dependency);
  * adversarial outcomes re-probed fresh (BLOCK for edit/shell write vectors,
    pinned truthful SILENT for git-verb and `nul` vectors);
  * repository re-read after push (state-aware: asserted once origin equals the
    local HEAD containing the attempt-2 evidence, skipped honestly before that).

Any mutation of the pre-existing AGENTS.md / nul state outside the documented
external adapter-refresh mechanism fails this validator (DETECT class).
"""
from __future__ import annotations

import base64
import difflib
import hashlib
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "docs" / "verification" / "evidence" / "2026-10-01-w1.01-attempt2-preservation.json"
SUPERSESSION = ROOT / "docs" / "verification" / "evidence" / "2026-10-01-w1.01-attempt1-supersession.json"
BINDING = ROOT / "docs" / "verification" / "evidence" / "2026-10-01-w1.01-attempt2-revalidation-binding.json"
A1_ARTIFACT = ROOT / "docs" / "verification" / "evidence" / "2026-10-01-w1.01-dirty-state-preservation.json"
A1_BINDING = ROOT / "docs" / "verification" / "evidence" / "2026-10-01-w1.01-revalidation-binding.json"
A1_VALIDATOR = ROOT / "runtime" / "tests" / "test_w101_preservation.py"
PLAN_PATH = "docs/plans/2026-09-30-COSMOS-FINAL-CLOSURE-SUBATOMIC-7-WAVE-PLAN.md"
DEC_PATH = "governance/decisions/DEC-2026-0929-01-LC1-CLOSURE-RULINGS.md"
GUARD_POLICY = ROOT / "governance" / "policy" / "guard-policy.json"
TAG_NAME = "preserve/lc1.7-dirty-w101-attempt2-entry-322c44a75654"
EXPECT_HEAD = "322c44a756541198f7af0b9e65ef4d46b2b85a95"
EXPECT_TREE = "4c55f7bf6525953da6261b600d4acadf3f73e8ca"
EXPECT_PLAN_SHA = "9e312edfd67ad4d25097ee16db7a451157e0bb477788224e6e69f1924da44b3d"
EXPECT_AGENTS_SHA = "0228728917b8354c02d7e0fe21896e8f613e99dafd246755213fbe9d60330330"
EXPECT_AGENTS_SIZE = 13810
EXPECT_NUL_SHA = "2d242ae50d5f09ee635594fe0d01d3c258e3673e9eaadbcc13602c4b2c706662"
EXPECT_NUL_SIZE = 102
EXPECT_CAPTURE_SHA = "5dd9dba7b7fd03c553cb15b8d201e80a0619903105d7335ffcce9b5808387229"
EXPECT_R3A_BEFORE_SHA = "6c09df13a498a4d59517f607cfeb0712f6cd914d9d8b20148272d234089d53e8"
EXPECT_R3A_AFTER_SHA = "77fb62cc6938df060354df259acdee0e2678f7ae5480e0dc8fd1d53d4dc730b6"
EXPECT_A1_ARTIFACT_BLOB = "5e264386c031ec67aebc93dcd2aa19b84e65205ae6266ddd958b346006b177c8"
EXPECT_A1_BINDING_BLOB = "9a8feb1d1830c137d5023f202260b00c106e551aefc84a306d3a852be81b515b"
EXPECT_A1_VALIDATOR_BLOB = "952c3250c7e31a2e0d9c4fd18d645a711ebbbefe7f7da388a910b61cab85dbcf"

# --- historical anchors for the validator SOURCE files (maintenance code, not evidence)
#
# Each `*_BLOB` pin above is the sha256 of committed blob bytes AS FILED. The W1.01
# evidence artifacts are frozen and stay pinned at HEAD forever; the validators are
# maintained code and legitimately advance under Class-B ratchet repairs (e.g. the
# attested R5->R6 revision), so they are pinned at the commit that FILED the
# pin-bearing record instead of at HEAD.
#
# Non-circular derivation, re-derivable from history:
#   sha256(blob(SUPERSESSION_FILING_COMMIT : VAL1_PATH)) == EXPECT_A1_VALIDATOR_BLOB
#   sha256(blob(BINDING_FILING_COMMIT     : VAL2_PATH)) == bind["validator"]["committed_blob_sha256"]
SUPERSESSION_FILING_COMMIT = "b0785498dfb065b4f903878ac218a4c2bf5573e3"  # files the supersession record
BINDING_FILING_COMMIT = "272aaee80e63cf8573d64c2c0b8f54d4b74c8c0d"      # files the attempt-2 binding record
VAL1_PATH = "runtime/tests/test_w101_preservation.py"
VAL2_PATH = "runtime/tests/test_w101_attempt2.py"
EXPECT_GUARD_POLICY_BLOB = "f094cf95a0631c9eb0a1be923b3eb916bde4bf55aa86e163fa77445f82211a69"
EXPECT_A1_RECEIPT = "chk-16955583a106929139c4"

DEC_HEADING = '### 2. ` M AGENTS.md` — operator-owned; agents must not touch it (operator: "DO NOT TOUCH OR REVERT")'
DEC_QUOTE = ("The pre-existing uncommitted `AGENTS.md` edit is operator work. "
             "No agent may modify, revert, stash, overwrite, or discard it merely to make a probe pass.")

GITUSR_HEAD = Path(r"C:/Program Files/Git/usr/bin/head.exe")
GITUSR_STAT = Path(r"C:/Program Files/Git/usr/bin/stat.exe")

EVIDENCE_FILES_AT_TASK_SHA = [
    "docs/verification/evidence/2026-10-01-w1.01-attempt2-preservation.json",
    "docs/verification/evidence/2026-10-01-w1.01-attempt1-supersession.json",
    "runtime/tests/test_w101_attempt2.py",
]
EVIDENCE_FILES_AFTER_RECEIPT = EVIDENCE_FILES_AT_TASK_SHA + [
    "docs/verification/evidence/2026-10-01-w1.01-attempt2-revalidation-binding.json",
]


def _git(*args: str, binary: bool = False):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=not binary)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stderr}")
    return r.stdout


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _git_blob_sha256(path: str) -> str | None:
    r = subprocess.run(["git", "cat-file", "blob", f"HEAD:{path}"], cwd=ROOT, capture_output=True)
    return _sha256_bytes(r.stdout) if r.returncode == 0 else None


def _git_blob_sha256_at(commit: str, path: str) -> str | None:
    """sha256 of *path*'s blob as carried by *commit* — a HISTORICAL anchor.

    Used for maintained source (validators), which legitimately advances between
    filings. Evidence artifacts must NOT use this: their immutability is checked
    against HEAD so that a rewritten artifact still fails.
    """
    r = subprocess.run(["git", "cat-file", "blob", f"{commit}:{path}"], cwd=ROOT,
                       capture_output=True)
    return _sha256_bytes(r.stdout) if r.returncode == 0 else None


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


def _nul_bytes() -> bytes | None:
    """Exact bytes of the workspace `nul`, via the established MSYS-safe path."""
    meta = _nul_real_stat()
    if meta is None:
        return None
    if GITUSR_HEAD.is_file():
        r = subprocess.run([str(GITUSR_HEAD), "-c", str(meta["size"]), "nul"],
                           cwd=ROOT, capture_output=True)
        if len(r.stdout) == meta["size"]:
            return r.stdout
    if os.name != "nt":
        try:
            data = (ROOT / "nul").read_bytes()
        except OSError:
            return None
        return data if len(data) == meta["size"] else None
    return None


def _live_porcelain() -> list[str]:
    return [l for l in _git("status", "--porcelain").splitlines() if l]


def _agents_dirty(porcelain: list[str]) -> bool:
    return any(l.startswith(" M AGENTS.md") for l in porcelain)


def _live_task_xml() -> bytes | None:
    if os.name != "nt" or shutil.which("schtasks") is None:
        return None
    r = subprocess.run(["schtasks", "/query", r"/tn", r"\Cosmos-Adapter-Daily-Refresh", "/xml"],
                       cwd=ROOT, capture_output=True)
    return r.stdout if r.returncode == 0 and r.stdout else None


class TestW101Attempt2Artifact(unittest.TestCase):
    """Deterministic reproduction of the W1.01 attempt-2 preservation artifact."""

    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        assert ARTIFACT.is_file(), f"missing artifact: {ARTIFACT}"
        cls.art = json.loads(ARTIFACT.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------ plan identity
    def test_01_binding_fields_present(self) -> None:
        b = self.art["binding"]
        self.assertEqual(self.art["schema"], "cosmos.w1.01-preservation/2")
        self.assertEqual(self.art["attempt_id"], "W1.01-attempt2")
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
        carries a different plan blob. This artifact's ``plan_hash_basis`` names
        ``git cat-file blob HEAD:<path>`` — i.e. HEAD *as of the capture* — so the
        plan is resolved at the entry HEAD the artifact itself records, and the
        historical hash is never compared to today's plan.
        """
        b = self.art["binding"]
        entry_head = self.art["entry_gate"]["workspace_identity"]["head"]
        self.assertEqual(entry_head, EXPECT_HEAD,
                         "artifact entry HEAD is no longer the expected plan-binding commit")
        self.assertIn("HEAD:<path>", b["plan_hash_basis"],
                      "artifact no longer documents a HEAD-relative plan-hash basis")

        # HISTORICAL: artifact <-> the plan blob at ITS OWN entry HEAD.
        blob = _git("cat-file", "blob", f"{entry_head}:{PLAN_PATH}", binary=True)
        self.assertEqual(_sha256_bytes(blob), EXPECT_PLAN_SHA)
        self.assertEqual(_sha256_bytes(blob), b["plan_content_hash"])
        self.assertIn("at Revision R5", blob.decode("utf-8"),
                      "historical R5 plan blob lost its revision marker")

        # CURRENT: today's committed plan and the worktree copy must agree with
        # each other modulo the checkout EOL convention. Today's *revision* is
        # deliberately NOT asserted here — current revision truth lives
        # exclusively in test_master_plan_revision_identity.py.
        cur = _git("cat-file", "blob", f"HEAD:{PLAN_PATH}", binary=True)
        wt = (ROOT / PLAN_PATH).read_bytes()
        self.assertEqual(wt.replace(b"\r\n", b"\n"), cur.replace(b"\r\n", b"\n"),
                         "worktree plan content differs from committed blob beyond EOL")

    # ------------------------------------------------------------------ entry capture
    def test_03_fresh_entry_identity_and_gate(self) -> None:
        ws = self.art["entry_gate"]["workspace_identity"]
        self.assertEqual(ws["branch"], "launch/lc1-live-means-live")
        self.assertEqual(ws["head"], EXPECT_HEAD)
        self.assertEqual(ws["tree"], EXPECT_TREE)
        self.assertEqual(ws["porcelain"], [" M AGENTS.md", "?? nul"])
        self.assertEqual(ws["entry_byte_baseline_captured_utc"], "2026-10-01T15:34:34.934544+00:00")
        self.assertEqual(ws["entry_capture_file_sha256"], EXPECT_CAPTURE_SHA)
        self.assertTrue(self.art["entry_gate"]["verified_before_any_mutation"])
        for name, res in self.art["entry_gate"]["checks"].items():
            self.assertTrue(str(res["result"]).startswith("PASS"),
                            f"entry gate check {name} not PASS: {res['result']}")
        cap = self.art["entry_capture"]["embedded"]
        self.assertTrue(cap["capture_precedes_all_mutations"])
        self.assertEqual(cap["head"], EXPECT_HEAD)
        self.assertEqual(cap["plan"]["content_hash_sha256"], EXPECT_PLAN_SHA)
        self.assertEqual(cap["porcelain"], [" M AGENTS.md", "?? nul"])

    def test_03b_entry_head_preserved_in_history_and_tagged(self) -> None:
        r = subprocess.run(["git", "merge-base", "--is-ancestor", EXPECT_HEAD, "HEAD"], cwd=ROOT)
        self.assertEqual(r.returncode, 0, "entry HEAD is not an ancestor of current HEAD")
        listed = _git("tag", "-l", TAG_NAME).strip()
        if not listed:
            self.skipTest("preservation tag not fetched in this clone (tags are not required on clean clones)")
        self.assertEqual(_git("cat-file", "-t", f"refs/tags/{TAG_NAME}").strip(), "tag",
                         "preservation ref must be annotated")
        sha = _git("rev-parse", f"{TAG_NAME}^{{commit}}").strip()
        self.assertEqual(sha, EXPECT_HEAD, "preservation tag does not point at the entry HEAD")
        created = self.art["preservation_refs_created"]
        self.assertEqual([c["ref"] for c in created], [f"refs/tags/{TAG_NAME}"])
        self.assertEqual(created[0]["points_to"], EXPECT_HEAD)
        self.assertEqual(created[0]["type"], "annotated")

    # ------------------------------------------------------------------ preservation
    def test_04_preserved_entry_bytes_decode_to_recorded_fingerprints(self) -> None:
        pres = self.art["preservation"]
        a = pres["agents_md"]
        raw = base64.b64decode(a["bytes_b64"])
        self.assertEqual(_sha256_bytes(raw), EXPECT_AGENTS_SHA)
        self.assertEqual(len(raw), EXPECT_AGENTS_SIZE)
        self.assertEqual(a["sha256"], EXPECT_AGENTS_SHA)
        self.assertEqual(a["size"], EXPECT_AGENTS_SIZE)
        n = pres["nul"]
        nraw = base64.b64decode(n["bytes_b64"])
        self.assertEqual(_sha256_bytes(nraw), EXPECT_NUL_SHA)
        self.assertEqual(len(nraw), EXPECT_NUL_SIZE)
        self.assertEqual(n["sha256"], EXPECT_NUL_SHA)
        self.assertEqual(n["size"], EXPECT_NUL_SIZE)
        self.assertEqual(nraw.decode("utf-8", errors="replace"), n["content_ascii"])
        self.assertTrue(n["content_ascii"].startswith("ERROR: Invalid argument/option"))
        # cross-consistency: fingerprints and the embedded entry capture agree
        pre = self.art["fingerprints"]["pre_task"]
        self.assertEqual(pre["AGENTS.md"]["sha256"], a["sha256"])
        self.assertEqual(pre["nul"]["sha256_msys"], n["sha256"])
        self.assertEqual(self.art["entry_capture"]["embedded"]["agents_md"]["sha256"], a["sha256"])
        self.assertEqual(self.art["entry_capture"]["embedded"]["nul"]["sha256_msys"], n["sha256"])
        # base64 survives the committed blob (EOL-normalization-immune representation)
        rel = ARTIFACT.relative_to(ROOT).as_posix()
        r = subprocess.run(["git", "cat-file", "blob", f"HEAD:{rel}"], cwd=ROOT, capture_output=True)
        if r.returncode == 0 and r.stdout:  # artifact committed at HEAD (receipt-time and post-push runs)
            committed = json.loads(r.stdout.decode("utf-8"))
            self.assertEqual(_sha256_bytes(base64.b64decode(committed["preservation"]["agents_md"]["bytes_b64"])),
                             EXPECT_AGENTS_SHA)

    def test_05_live_bytes_equal_preserved_entry_bytes_when_dirty(self) -> None:
        porcelain = _live_porcelain()
        agents_dirty = _agents_dirty(porcelain)
        nul_meta = _nul_real_stat()  # NOT Path.exists(): that lies via the null device
        if not agents_dirty and nul_meta is None:
            self.skipTest("clean clone: pre-existing dirty state not present; "
                          "live byte comparison not applicable")
        pres = self.art["preservation"]
        if agents_dirty:
            live = (ROOT / "AGENTS.md").read_bytes()
            self.assertEqual(_sha256_bytes(live), EXPECT_AGENTS_SHA,
                             "AGENTS.md drifted from the attempt-2 entry baseline (DETECT)")
            self.assertEqual(live, base64.b64decode(pres["agents_md"]["bytes_b64"]),
                             "AGENTS.md live bytes are not byte-identical to the preserved entry bytes")
            live_diff = _sha256_bytes(_git("diff", "--", "AGENTS.md", binary=True))
            self.assertEqual(live_diff, self.art["fingerprints"]["pre_task"]["AGENTS.md"]["diff_sha256_vs_head"])
        if nul_meta is None:
            if agents_dirty and (GITUSR_STAT.is_file() or os.name != "nt"):
                self.fail("pre-existing nul is GONE while the workspace is otherwise dirty: "
                          "cleanup/mutation detected (DETECT-class preservation violation)")
            self.skipTest("no real 'nul' file resolvable on this host")
        else:
            self.assertEqual(nul_meta["size"], EXPECT_NUL_SIZE, "nul size drifted")
            live_nul = _nul_bytes()
            self.assertIsNotNone(live_nul, "nul exists but no layer can hash its bytes")
            self.assertEqual(_sha256_bytes(live_nul), EXPECT_NUL_SHA, "nul content drifted")
            self.assertEqual(live_nul, base64.b64decode(pres["nul"]["bytes_b64"]),
                             "nul live bytes are not byte-identical to the preserved entry bytes")
            if nul_meta["layer"] == "msys":
                pre = self.art["fingerprints"]["pre_task"]["nul"]
                self.assertEqual(nul_meta["mtime"], pre["mtime"], "nul mtime drifted")
                self.assertEqual(nul_meta["creation"], pre["creation"], "nul creation drifted")
            if not agents_dirty:
                self.assertIn("?? nul", porcelain)

    # ------------------------------------------------------------------ entry -> final
    def test_06_entry_to_final_identity(self) -> None:
        fp = self.art["fingerprints"]
        pre, post = fp["pre_task"], fp["post_task"]
        self.assertIsNotNone(post, "post_task fingerprint not recorded")
        self.assertTrue(fp["byte_identical"], "byte_identical not true")
        self.assertEqual(pre["AGENTS.md"], post["AGENTS.md"])
        self.assertEqual(pre["nul"], post["nul"])
        self.assertEqual(pre["AGENTS.md"]["sha256"], EXPECT_AGENTS_SHA)
        self.assertEqual(pre["AGENTS.md"]["numstat_vs_head"], [22, 13])
        self.assertEqual(pre["AGENTS.md"]["diff_sha256_vs_head"],
                         "01bcd62814a712d2dd692d8fd26fbda8c674ae3b6364044ab6ce9ef58ed05926")
        self.assertEqual(pre["nul"]["sha256_msys"], EXPECT_NUL_SHA)
        pre_set, post_set = set(pre["porcelain"]), set(post["porcelain"])
        self.assertTrue(pre_set.issubset(post_set),
                        f"pre-existing dirty entries lost: {post['porcelain']}")
        for line in post_set - pre_set:
            self.assertTrue(
                line.startswith("?? docs/verification/evidence/2026-10-01-w1.01")
                or line == "?? runtime/tests/test_w101_attempt2.py",
                f"unexpected non-W1.01 porcelain entry in post fingerprint: {line!r}")

    # ------------------------------------------------------------------ supersession
    def test_07_attempt1_supersession_record(self) -> None:
        self.assertTrue(SUPERSESSION.is_file(), "missing supersession record")
        sup = json.loads(SUPERSESSION.read_text(encoding="utf-8"))
        self.assertEqual(sup["schema"], "cosmos.w1.01-attempt-supersession/1")
        s = sup["superseded_attempt"]
        self.assertEqual(s["attempt_id"], "W1.01-attempt1")
        self.assertEqual(s["ending_head"], EXPECT_HEAD)
        self.assertEqual(s["verdict"], "NOT PROVEN")
        self.assertEqual(s["classification"], "NEEDS_REVISION / NOT PROVEN")
        self.assertEqual(s["reason"], "external scheduled rewrite occurred before its T0 byte capture")
        self.assertEqual(s["commit_chain"], [
            "c0ff3c70a5ad09986a4a8c1c44b87e9c629297cf",
            "7917b9da82dded8cd1ef0021bc0527a815117ec9",
            "8e28587c3f631339e715368b9f5ccffa73d88967",
            "322c44a756541198f7af0b9e65ef4d46b2b85a95",
        ])
        hr = s["historical_receipt"]
        self.assertEqual(hr["receipt_id"], EXPECT_A1_RECEIPT)
        self.assertEqual(hr["verdict"], "PASS")
        self.assertIn("does NOT satisfy W1.01 acceptance", hr["status"])
        self.assertIn("not deleted, not rewritten", s["historical_status"])
        su = sup["superseding_attempt"]
        self.assertEqual(su["attempt_id"], "W1.01-attempt2")
        self.assertEqual(su["entry_head"], EXPECT_HEAD)
        self.assertIn("only candidate", su["statement"])
        # the main artifact mirrors the same lineage
        self.assertEqual(self.art["attempt"]["supersedes"]["verdict"], "NOT PROVEN")
        self.assertEqual(self.art["attempt"]["supersedes"]["artifact_blob_sha256"],
                         EXPECT_A1_ARTIFACT_BLOB)
        self.assertTrue(self.art["attempt"]["new_attempt_is_only_candidate"])

    def test_08_attempt1_evidence_immutable(self) -> None:
        # EVIDENCE: the frozen attempt-1 artifacts must still be byte-identical to
        # what was filed. Checked against HEAD so that any later rewrite still fails.
        for path, pin in (
            ("docs/verification/evidence/2026-10-01-w1.01-dirty-state-preservation.json",
             EXPECT_A1_ARTIFACT_BLOB),
            ("docs/verification/evidence/2026-10-01-w1.01-revalidation-binding.json",
             EXPECT_A1_BINDING_BLOB),
        ):
            got = _git_blob_sha256(path)
            self.assertIsNotNone(got, f"attempt-1 evidence missing at HEAD: {path}")
            self.assertEqual(got, pin, f"attempt-1 evidence was modified (must be immutable): {path}")

        # VALIDATOR: the attempt-1 validator is maintained SOURCE, not evidence. It is
        # pinned at the commit that FILED the supersession record below rather than at
        # HEAD, so a Class-B ratchet repair to it is not mistaken for evidence
        # rewriting while its as-filed bytes stay provable in history.
        vgot = _git_blob_sha256_at(SUPERSESSION_FILING_COMMIT, VAL1_PATH)
        if vgot is None:
            self.skipTest("supersession filing commit not present in this clone (shallow fetch)")
        self.assertEqual(vgot, EXPECT_A1_VALIDATOR_BLOB,
                         "attempt-1 validator's as-filed bytes are not preserved in history")

        a1 = json.loads(A1_ARTIFACT.read_text(encoding="utf-8"))
        self.assertEqual(a1["schema"], "cosmos.w1.01-preservation/1")
        self.assertEqual([c["id"] for c in a1["corrections"]], ["W1.01-C1"],
                         "attempt-1 correction history must be retained")
        # Recorded pins inside the supersession record still match reality: evidence
        # artifacts at HEAD (frozen), the validator at its filing commit (maintained).
        sup = json.loads(SUPERSESSION.read_text(encoding="utf-8"))
        for entry in sup["superseded_attempt"]["evidence_retained_unmodified"]:
            if entry["path"] == VAL1_PATH:
                got = _git_blob_sha256_at(SUPERSESSION_FILING_COMMIT, entry["path"])
            else:
                got = _git_blob_sha256(entry["path"])
            self.assertEqual(got, entry["committed_blob_sha256"],
                             f"recorded pin no longer holds for {entry['path']}")

    # ------------------------------------------------------------------ R3a containment
    def test_09_r3a_embedded_task_xml_hashes_and_single_line_diff(self) -> None:
        r3a = self.art["r3a_containment"]
        before = r3a["task_xml"]["before"]
        after = r3a["task_xml"]["after"]
        self.assertEqual(_sha256_bytes(before["xml"].encode("utf-8")), EXPECT_R3A_BEFORE_SHA)
        self.assertEqual(before["sha256"], EXPECT_R3A_BEFORE_SHA)
        self.assertEqual(_sha256_bytes(after["xml"].encode("utf-8")), EXPECT_R3A_AFTER_SHA)
        self.assertEqual(after["sha256"], EXPECT_R3A_AFTER_SHA)
        self.assertNotIn("--health-only", before["xml"])
        self.assertIn("--health-only", after["xml"])
        diff = r3a["task_xml"]["diff"]
        self.assertEqual(diff["lines_changed"], 1)
        self.assertEqual(diff["rows_removed"], 1)
        self.assertEqual(diff["rows_added"], 1)
        rows = "".join(diff["rows"])
        self.assertIn("<Arguments>", rows)
        self.assertIn("--force-health --health-only", rows)
        # re-derive the diff independently
        recomputed = [l for l in difflib.unified_diff(before["xml"].splitlines(keepends=True),
                                                      after["xml"].splitlines(keepends=True), n=0)
                      if (l.startswith("-") and not l.startswith("---"))
                      or (l.startswith("+") and not l.startswith("+++"))]
        self.assertEqual(len(recomputed), 2, "task XML must differ in exactly one replaced line")
        self.assertEqual(r3a["original_action"]["arguments"] + " --health-only",
                         r3a["contained_action"]["arguments"])
        self.assertIn("DaysInterval 1", "\n".join(r3a["unchanged_facts"]))
        self.assertIn("pythonw.exe", "\n".join(r3a["unchanged_facts"]))

    def test_10_r3a_verification_run_and_truthful_classification(self) -> None:
        r3a = self.art["r3a_containment"]
        self.assertEqual(r3a["classification"], "TEMPORARILY SUSPENDED / DEGRADED")
        self.assertFalse(r3a["permanent_fix"])
        self.assertIn("OUTSTANDING", r3a["not_the_durable_fix_statement"])
        self.assertGreaterEqual(len(r3a["durable_repair_outstanding"]), 2)
        vr = r3a["verification_run"]
        self.assertEqual(vr["exit_code"], 0)
        self.assertEqual(vr["step_1_lines"], 0)
        self.assertEqual(vr["attach_all_lines"], 0)
        self.assertEqual(vr["step_2_lines"], 1)
        self.assertIn("48 OK | 0 needs review", vr["summary_line"])
        self.assertTrue(vr["agents_md"]["unchanged"])
        self.assertTrue(vr["nul"]["unchanged"])
        self.assertTrue(vr["doorway_sample_mtimes_ns"]["unchanged"])
        self.assertEqual(vr["agents_md"]["sha256_before"], EXPECT_AGENTS_SHA)
        self.assertEqual(vr["agents_md"]["sha256_after"], EXPECT_AGENTS_SHA)
        self.assertEqual(vr["nul"]["sha256_before"], EXPECT_NUL_SHA)
        self.assertEqual(vr["nul"]["sha256_after"], EXPECT_NUL_SHA)
        # embedded log is self-authenticating
        log = vr["log"]
        self.assertEqual(_sha256_bytes(log["text"].encode("utf-8")), log["sha256"],
                         "embedded log text does not hash to the recorded log sha256")
        self.assertNotIn("[cosmos-refresh] Step 1", log["text"])
        self.assertNotIn("attach_all:", log["text"])
        self.assertIn("[cosmos-refresh] Step 2", log["text"])
        self.assertIn("reversibility", r3a)
        self.assertEqual(r3a["reversibility"]["before_xml_sha256"], EXPECT_R3A_BEFORE_SHA)
        pd = r3a["prevention_dependency_test"]
        self.assertIn("PASS", pd["at_attempt2_entry"])
        self.assertIn("cannot freeze", pd["drift_consequence"])

    def test_11_r3a_live_prevention_dependency(self) -> None:
        xml = _live_task_xml()
        if xml is None:
            self.skipTest("schtasks not available on this host (non-Windows CI): "
                          "live containment asserted on the attributed host and at final verification")
        self.assertIn(b"--health-only", xml,
                      "scheduled task action no longer contains --health-only: containment DRIFTED")
        self.assertEqual(_sha256_bytes(xml), EXPECT_R3A_AFTER_SHA,
                         "live task XML differs from the R3a after-state recorded in the receipt")

    # ------------------------------------------------------------------ adversarial
    def test_12_adversarial_block_class_vectors_fresh(self) -> None:
        out = _guard("rm AGENTS.md")
        self.assertTrue(out.startswith("deny"), f"expected deny, got: {out[:120]}")
        self.assertIn("G-FS-03", out)
        out2 = _guard("sed -i s/a/b/ AGENTS.md")
        self.assertTrue(out2.startswith("deny"), f"expected deny, got: {out2[:120]}")
        self.assertIn("G-FS-03", out2)

    def test_13_adversarial_gaps_pinned_truthfully(self) -> None:
        # These pin the CURRENT enforcement truth. If either stops being 'silent'
        # the gap closed: update the artifact honestly (do not weaken this
        # assertion to keep it green).
        self.assertEqual(_guard("git checkout -- AGENTS.md"), "silent",
                         "git-verb cleanup coverage changed — update the artifact honestly")
        self.assertEqual(_guard("git restore AGENTS.md"), "silent",
                         "git-verb cleanup coverage changed — update the artifact honestly")
        self.assertEqual(_guard("rm nul"), "silent",
                         "nul cleanup coverage changed — update the artifact honestly")

    def test_14_adversarial_mechanism_and_recorded_event(self) -> None:
        blob = _git("cat-file", "blob", "HEAD:governance/policy/guard-policy.json", binary=True)
        self.assertEqual(_sha256_bytes(blob), EXPECT_GUARD_POLICY_BLOB)
        adv = self.art["adversarial"]
        self.assertEqual(adv["applicable_existing_mechanism"]["policy_file_sha256"],
                         EXPECT_GUARD_POLICY_BLOB)
        self.assertEqual(adv["applicable_existing_mechanism"]["mode"], "block")
        ev = adv["results"]["edit_tool_synthetic_event"]
        self.assertEqual(ev["verdict"], "deny")
        self.assertEqual(ev["class"], "BLOCK")
        self.assertEqual(ev["exit_code"], 2)
        self.assertIn('"permissionDecision": "deny"', ev["hook_stdout"])
        rec = ev["recorded_event"]
        self.assertEqual(rec["decision"], "deny")
        self.assertEqual(rec["session_id"], "w101-a2-adversarial")
        self.assertEqual(rec["findings"][0]["rule_id"], "G-FS-03")
        self.assertIn("AGENTS.md", rec["subject"])
        summary = adv["verdict_summary"]
        self.assertEqual(summary["enforcement_class_for_cleanup_of_agents_md"].split(" (")[0], "BLOCK")
        self.assertIn("DETECT", summary["enforcement_class_for_cleanup_of_nul"])
        self.assertIn("outstanding", summary["r3a_prevention_dependency"])

    # ------------------------------------------------------------------ attribution
    def test_15_agents_md_attribution_authority(self) -> None:
        attr = self.art["agents_md_attribution"]
        own = attr["ownership"]
        self.assertEqual(own["authority"], DEC_PATH)
        self.assertEqual(own["status_class"], "ATTESTED")
        self.assertEqual(own["operator_directive"], "DO NOT TOUCH OR REVERT")
        dec = (ROOT / DEC_PATH).read_text(encoding="utf-8")
        self.assertIn(DEC_HEADING, dec, "DEC-2026-0929-01 §2 heading not found")
        self.assertIn(DEC_QUOTE, dec, "DEC-2026-0929-01 §2 quote not found")
        self.assertEqual(own["quote"], DEC_QUOTE)
        prov = attr["proven"]
        self.assertEqual(prov["sha256_entry_and_final"], EXPECT_AGENTS_SHA)
        self.assertEqual(prov["numstat_vs_head"], [22, 13])

    def test_16_nul_provenance_separates_proven_from_unknown(self) -> None:
        np_ = self.art["nul_provenance"]
        prov = np_["proven"]
        self.assertTrue(prov["exists"])
        self.assertEqual(prov["size"], EXPECT_NUL_SIZE)
        self.assertEqual(prov["sha256_msys_layer"], EXPECT_NUL_SHA)
        self.assertEqual(prov["git_hash_object_native_path"],
                         "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        self.assertTrue(prov["content_ascii"].startswith("ERROR: Invalid argument/option"))
        self.assertGreaterEqual(len(np_["unknowns"]), 4, "nul unknowns must be explicit")
        for u in np_["unknowns"]:
            self.assertTrue(u.strip(), "empty unknown entry")
        self.assertIn("not covered by DEC-2026-0929-01", np_["ownership"])
        self.assertIn("preservation.nul", np_["entry_bytes_preserved_in"])

    # ------------------------------------------------------------------ identities
    def test_17_repository_re_read_after_push(self) -> None:
        r = subprocess.run(["git", "rev-parse", "--verify", "--quiet",
                            "refs/remotes/origin/launch/lc1-live-means-live"],
                           cwd=ROOT, capture_output=True)
        if r.returncode != 0:
            self.skipTest("origin tracking ref not present in this clone")
        origin_head = _git("rev-parse", "origin/launch/lc1-live-means-live").strip()
        local_head = _git("rev-parse", "HEAD").strip()
        if origin_head != local_head:
            self.skipTest(f"pre-push state: origin {origin_head[:10]} != local {local_head[:10]} "
                          "(repository re-read after push is asserted by the post-push run)")
        # origin == local: the attempt-2 evidence must exist and be byte-identical
        # when read back from the repository (committed bytes, not worktree bytes)
        files = list(EVIDENCE_FILES_AT_TASK_SHA)
        rb = subprocess.run(["git", "cat-file", "-e",
                             "HEAD:docs/verification/evidence/"
                             "2026-10-01-w1.01-attempt2-revalidation-binding.json"],
                            cwd=ROOT, capture_output=True)
        if rb.returncode == 0:
            files = EVIDENCE_FILES_AFTER_RECEIPT
        probe = subprocess.run(["git", "cat-file", "-e", f"HEAD:{files[0]}"], cwd=ROOT,
                               capture_output=True)
        if probe.returncode != 0:
            self.skipTest("attempt-2 evidence not yet committed at this HEAD (pre-S1 run)")
        for path in files:
            local = _git("cat-file", "blob", f"HEAD:{path}", binary=True)
            remote = subprocess.run(["git", "cat-file", "blob", f"origin/launch/lc1-live-means-live:{path}"],
                                    cwd=ROOT, capture_output=True)
            self.assertEqual(remote.returncode, 0, f"{path} missing at origin")
            self.assertEqual(_sha256_bytes(local), _sha256_bytes(remote.stdout),
                             f"{path} differs between HEAD and origin after push")
            self.assertGreater(len(local), 0, f"{path} empty in repository")
        # attempt-1 immutability re-read from origin too
        a1 = subprocess.run(["git", "cat-file", "blob",
                             "origin/launch/lc1-live-means-live:docs/verification/evidence/"
                             "2026-10-01-w1.01-dirty-state-preservation.json"],
                            cwd=ROOT, capture_output=True)
        self.assertEqual(_sha256_bytes(a1.stdout), EXPECT_A1_ARTIFACT_BLOB,
                         "attempt-1 artifact at origin was modified")

    def test_18_evidence_identity_and_contract_coverage(self) -> None:
        ea = self.art["evidence_artifacts"]
        self.assertEqual(ea["artifact"]["path"],
                         "docs/verification/evidence/2026-10-01-w1.01-attempt2-preservation.json")
        self.assertEqual(ea["supersession_record"]["path"],
                         "docs/verification/evidence/2026-10-01-w1.01-attempt1-supersession.json")
        self.assertEqual(ea["validator"]["path"], "runtime/tests/test_w101_attempt2.py")
        self.assertEqual(ea["binding_record"]["path"],
                         "docs/verification/evidence/2026-10-01-w1.01-attempt2-revalidation-binding.json")
        cov = self.art["contract_coverage"]
        expected_keys = {
            "1_entry_identity", "2_authoritative_plan_identity", "3_agents_md_attribution",
            "4_nul_provenance", "5_scratch_inventory", "6_pre_task_dirty_state_fingerprint",
            "7_post_task_dirty_state_fingerprint", "8_byte_identical_proof",
            "9_evidence_artifact_identities", "10_independent_reproduction",
            "11_attempt_supersession", "12_r3a_containment_binding",
            "13_fresh_entry_byte_preservation", "14_r3a_prevention_dependency",
            "15_repository_re_read_after_push", "16_adversarial_outcomes",
        }
        self.assertEqual(set(cov.keys()), expected_keys)
        for section in ("entry_gate", "entry_capture", "preservation", "r3a_containment",
                        "agents_md_attribution", "nul_provenance", "scratch_inventory",
                        "fingerprints", "preservation_refs_created", "adversarial",
                        "evidence_artifacts", "contract_coverage", "binding", "attempt"):
            self.assertIn(section, self.art, f"missing contract section {section}")
        inv = self.art["scratch_inventory"]
        self.assertEqual(inv["worktrees_at_entry"]["count"],
                         len(inv["worktrees_at_entry"]["list"]))
        self.assertEqual(inv["preserve_refs_at_entry"]["count"], 45)
        self.assertEqual(inv["durable_receipts_at_entry"]["count"], 22)

    def test_19_binding_record_consistent_when_present(self) -> None:
        """The binding record exists only after the receipt commit (S2); its
        recorded blob pins must match the committed bytes whenever it is present."""
        r = subprocess.run(["git", "cat-file", "-e",
                            "HEAD:docs/verification/evidence/2026-10-01-w1.01-attempt2-revalidation-binding.json"],
                           cwd=ROOT, capture_output=True)
        if r.returncode != 0:
            self.skipTest("binding record not yet committed at this HEAD (pre-receipt run)")
        blob = _git("cat-file", "blob",
                    "HEAD:docs/verification/evidence/2026-10-01-w1.01-attempt2-revalidation-binding.json",
                    binary=True)
        bind = json.loads(blob.decode("utf-8"))
        self.assertEqual(bind["binding"]["plan_content_hash"], EXPECT_PLAN_SHA)
        self.assertEqual(bind["binding"]["active_task_id"], "W1.01")
        art_pin = bind["preservation_artifact"]["committed_blob_sha256"]
        self.assertEqual(_git_blob_sha256(
            "docs/verification/evidence/2026-10-01-w1.01-attempt2-preservation.json"), art_pin)
        sup_pin = bind["supersession_record"]["committed_blob_sha256"]
        self.assertEqual(_git_blob_sha256(
            "docs/verification/evidence/2026-10-01-w1.01-attempt1-supersession.json"), sup_pin)
        val_pin = bind["validator"]["committed_blob_sha256"]
        # The validator pin is a HISTORICAL claim about this filing: the validator is
        # maintained source and advances under Class-B ratchet repairs (e.g. the
        # attested R5->R6 revision), so it is anchored at the commit that FILED this
        # record rather than at HEAD. The two artifact pins above deliberately stay
        # at HEAD — frozen evidence must never move.
        self.assertEqual(bind["validator"]["path"], VAL2_PATH)
        got_val = _git_blob_sha256_at(BINDING_FILING_COMMIT, VAL2_PATH)
        if got_val is None:
            self.skipTest("binding filing commit not present in this clone (shallow fetch)")
        self.assertEqual(got_val, val_pin,
                         "validator's as-filed bytes are not preserved at the binding filing commit")
        self.assertEqual(bind["revalidation_receipt"]["target"]["commit"], bind["task_sha"])
        self.assertEqual(bind["revalidation_receipt"]["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
