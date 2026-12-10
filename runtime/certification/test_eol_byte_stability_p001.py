"""P0-01 — hash-bound evidence byte stability (DEC-2026-1006-01 §K.2, P0-01).

Fixed finite claim: every artifact whose *recorded* SHA-256 is recomputed from
WORKTREE bytes by live verification (``cosmos_live_attestation``:
``observed_live_result.evidence_sha256``, ``dependencies[].sha256``,
``activation.bound_paths[].sha256``) must reproduce that digest identically
after any checkout — any platform, any ``core.autocrlf``/``core.eol``.

The defect this locks (reproduced before the fix): with only ``* text=auto``,
checkout EOL is *platform-native* (Windows → CRLF regardless of autocrlf;
Linux/CI → LF), while the recorded digests were captured from this Windows
host's worktree — 85 paths recorded CRLF-form, 3 paths recorded LF-form. A
clean Windows clone therefore broke the LF-recorded evidence digest(s), and a
clean LF checkout broke 223 of 244 checks. The fix pins each bound path's
checkout form with ``text eol=crlf`` / ``text eol=lf`` in ``.gitattributes``
(attribute beats every config), changing no blob and no recorded digest.

Exit bounds proven here (P0-01 report): pinned reproduction under four configs
(including Windows autocrlf=true, Windows autocrlf=false, LF-simulation and
autocrlf=input), rule-removal detection, conversion-violation detection,
deliberately-misconfigured-rule detection, historical R5/R6 hashes from their
historical blobs, and no unrelated path normalized.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CRLF = b"\r\n"
ATTEST_GLOB = "governance/obligations/attestations/*.json"

WAVE_PLAN = "docs/plans/2026-09-30-COSMOS-FINAL-CLOSURE-SUBATOMIC-7-WAVE-PLAN.md"
R5_PLAN_SHA256 = "9e312edfd67ad4d25097ee16db7a451157e0bb477788224e6e69f1924da44b3d"
R6_PLAN_SHA256 = "eb27cd9afdff3bba5ad6277d26696157bef3be6b68541a1ec2f3f96431454d2b"
R5_ANCHORS = ("2ef62059069c2d2c26e92ec895a05c79ac000863",  # W1.01 preservation entry HEAD
              "322c44a756541198f7af0b9e65ef4d46b2b85a95")  # W1.01 attempt2 entry HEAD

# Paths whose recorded digests match NEITHER checkout form of their current
# blob: pre-existing content-staleness rows (the signed content itself moved
# on — P0-01 discovery, classified DEFERRED_FINDING in the P0-01 report; not
# byte-stability attributable: they fail identically on every checkout). The
# set is asserted EXACTLY in both directions — if a row is re-signed, this
# allowlist must be updated in the same change.
STALE_ALLOWLIST = frozenset({
    "tools/cosmos_capability_health.py",
    "tools/cosmos_check_runner.py",
    "tools/cosmos_fs_watcher.py",
    "tools/cosmos_obligations.py",
})

# X-170 (2026-12-09): two historical attestations bind implementation paths of
# the retired web UI. The paths are gone from the tree on purpose, so there is
# no worktree form to hash; live verification reports them missing rather than
# fabricating a digest. The set is asserted EXACTLY — a retired path that
# reappears, or any other bound path that goes missing, fails the suite.
RETIRED_ALLOWLIST = frozenset({
    "tools/cosmos_control_center.py",
    "tools/cosmos_studio_app.py",
})

# Adversarial checkout configurations. TRUE vs (FALSE+EOL=LF) is the pair that
# diverges for unpinned text on every platform (Windows native CRLF vs LF),
# so it detects missing pins on Windows AND Linux runners alike.
CHECKOUT_CONFIGS = {
    "win_autocrlf_true": ["-c", "core.autocrlf=true"],
    "win_autocrlf_false": ["-c", "core.autocrlf=false"],
    "lf_sim": ["-c", "core.autocrlf=false", "-c", "core.eol=lf"],
    "ci_autocrlf_input": ["-c", "core.autocrlf=input"],
}

UNPINNED_SENTINELS = ("README.md", "docs/VISION.md", "runtime/certification/test_w101_attempt2.py")


def _git(*args: str, binary: bool = False, cwd: Path = ROOT, timeout: int = 90):
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                       text=not binary, timeout=timeout,
                       stdin=subprocess.DEVNULL)  # never inherit stdin (host wedge)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stderr}")
    return r.stdout


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _blob(rev: str, path: str) -> bytes:
    return _git("cat-file", "blob", f"{rev}:{path}", binary=True)


def _bound_rows() -> list[tuple[str, str, str]]:
    """All (kind, attestation-file, path, recorded-digest) bindings.

    Walks every ``(path, sha256)`` pair and every ``evidence`` /
    ``evidence_sha256`` pair found anywhere inside the signed attestations —
    the same surface ``_activation_reason`` / ``_dependencies_reason`` /
    ``_evidence_reason`` re-verify live.
    """
    rows: list[tuple[str, str, str, str]] = []
    for name in sorted(p.as_posix() for p in ROOT.glob(ATTEST_GLOB)):
        att = json.loads((ROOT / name).read_text(encoding="utf-8"))
        att_id = Path(name).name

        def walk(node) -> None:
            if isinstance(node, dict):
                p, s = node.get("path"), node.get("sha256")
                if isinstance(p, str) and isinstance(s, str) and re.fullmatch(r"(sha256:)?[0-9a-f]{64}", s):
                    rows.append(("pair", att_id, p, s.removeprefix("sha256:")))
                if isinstance(node.get("evidence"), str) and isinstance(node.get("evidence_sha256"), str):
                    rows.append(("evidence", att_id, node["evidence"],
                                 node["evidence_sha256"].removeprefix("sha256:")))
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for x in node:
                    walk(x)

        walk(att)
    return rows


def _pin_classes(rows) -> tuple[dict[str, str | None], dict[str, set[str]]]:
    """(path -> pinned class, path -> set of row digests derivable from the
    current content's two checkout forms).

    Derived from WORKTREE bytes (cheap: no per-path git calls — this runs in
    ``setUpClass``, i.e. once per isolated test process). The candidate form
    set ``{LF-form, CRLF-form}`` of the worktree equals that of the canonical
    blob whenever they are equal modulo EOL — which ``test_02`` asserts
    independently; a content-divergent worktree is caught there and shifts a
    path out of the allowlist in ``test_03``.

    Class ``lf``/``crlf`` when some recorded digest equals that checkout form;
    ``None`` when no recorded digest is derivable (stale rows — pin class
    cannot be derived from stale digests). Raises on a path whose recorded
    digests exist in BOTH forms (pinned form could never satisfy both).
    """
    by_path: dict[str, set[str]] = {}
    for _, _, path, rec in rows:
        by_path.setdefault(path, set()).add(rec)
    out: dict[str, str | None] = {}
    derivable: dict[str, set[str]] = {}
    for path, recs in by_path.items():
        wt = (ROOT / path).read_bytes()
        lf_form = wt.replace(CRLF, b"\n")
        crlf_form = lf_form.replace(b"\n", CRLF)
        lf_rec = {r for r in recs if _sha256(lf_form) == r}
        crlf_rec = {r for r in recs if _sha256(crlf_form) == r}
        derivable[path] = lf_rec | crlf_rec
        derived = {cls for cls, hit in (("lf", lf_rec), ("crlf", crlf_rec)) if hit}
        if len(derived) > 1:
            raise AssertionError(
                f"{path}: recorded digests exist in BOTH EOL forms {sorted(recs)} — "
                "a single pin cannot reproduce both; escalation required")
        out[path] = derived.pop() if derived else None
    return out, derivable


def _check_eol_batch(paths: list[str], cwd: Path = ROOT) -> dict[str, str]:
    """One ``git check-attr`` call for many paths: {path -> eol value}."""
    if not paths:
        return {}
    out = _git("check-attr", "eol", "--", *paths, cwd=cwd)
    result = {}
    for line in out.splitlines():  # "<path>: eol: <value>"
        path, sep, value = line.partition(": eol: ")
        if sep:
            result[path] = value.strip()
    return result


def _check_eol(path: str, cwd: Path = ROOT) -> str:
    out = _git("check-attr", "eol", "--", path, cwd=cwd)
    return out.rsplit(": ", 1)[-1].strip()


def _check_attr_value(attr: str, path: str, cwd: Path = ROOT) -> str:
    out = _git("check-attr", attr, "--", path, cwd=cwd)
    return out.rsplit(": ", 1)[-1].strip()


def _extract(paths: list[str], config: list[str], prefix: Path, cwd: Path = ROOT) -> None:
    prefix.mkdir(parents=True, exist_ok=True)
    _git(*config, "checkout-index", "-f", "--prefix", str(prefix) + "/", "--", *paths,
         cwd=cwd)


class TestEolByteStabilityP001(unittest.TestCase):
    """P0-01 exit-bound regression suite."""

    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.all_rows = _bound_rows()
        cls.all_paths = sorted({p for _, _, p, _ in cls.all_rows})
        missing = {p for p in cls.all_paths if not (ROOT / p).is_file()}
        assert missing == set(RETIRED_ALLOWLIST), (
            "attestation-bound paths missing from the worktree must be exactly the "
            f"retired-by-X-170 set: missing={sorted(missing)} "
            f"allowlist={sorted(RETIRED_ALLOWLIST)}")
        cls.rows = [r for r in cls.all_rows if r[2] not in missing]
        cls.paths = sorted({p for _, _, p, _ in cls.rows})
        cls.pin_class, cls.derivable_recs = _pin_classes(cls.rows)
        assert cls.rows, "no attestation-bound rows found — census source moved"

    # ------------------------------------------------------------ 1. pins present
    def test_01_every_hash_bound_path_has_a_pinned_eol(self) -> None:
        """Rule removal is detected: each bound path's ``eol`` must resolve to
        lf/crlf (exit bound 4a; removal -> ``unspecified`` -> failure)."""
        missing = []
        wrong = []
        pinned_map = _check_eol_batch(self.paths)
        for path in self.paths:
            pinned = pinned_map.get(path, "unspecified")
            if pinned == "unspecified":
                missing.append(path)
                continue
            expected = self.pin_class[path]
            if expected is not None and pinned != expected:
                wrong.append((path, pinned, expected))
        self.assertEqual(missing, [],
                         "hash-bound paths without an EOL pin (rule removed or never added)")
        self.assertEqual(wrong, [], "pinned EOL does not match the recorded-digest form")

    def test_01b_preexisting_lf_rules_intact(self) -> None:
        """The pre-existing governance/hook LF pins must survive this change."""
        for path in (".githooks/commit-msg", ".githooks/pre-commit",
                     "governance/obligations/ledger.jsonl"):
            self.assertEqual(_check_eol(path), "lf", f"{path} lost its eol=lf pin")

    # ------------------------------------------------- 2. worktree form == pin
    def test_02_worktree_bytes_match_the_pinned_checkout_form(self) -> None:
        """A hash-bound file whose line endings were silently converted (or
        whose pin was violated) must not pass: worktree bytes must equal the
        pinned checkout form of the canonical blob.

        Chain (two independent git facts imply the equality exactly):

        * ``git status --porcelain`` clean for the path  ⟹ worktree content
          equals the blob modulo EOL (the clean filter) — content divergence,
          wrong-EOL-shape-that-normalizes-equal, deletion and untracked states
          all show up as porcelain lines here;
        * worktree matches its pin's shape (self-conversion round-trip:
          uniform-CRLF for ``eol=crlf``, CRLF-free for ``eol=lf``)  ⟹
          combined with the above, worktree bytes == pinned form of the blob.

        (Exit bound 3 + line-ending-conversion negative case; the blob forms
        themselves are also pinned in ``test_06`` for historical revisions.)"""
        violations = []
        pinned_map = _check_eol_batch(self.paths)
        porcelain = _git("status", "--porcelain=v1", "--", *self.paths)
        dirty = {line[3:].split(" -> ")[-1] for line in porcelain.splitlines()
                 if len(line) >= 4}
        for path in self.paths:
            pinned = pinned_map[path]
            if pinned not in ("crlf", "lf"):
                self.fail(f"{path}: unpinned hash-bound path")
            actual = (ROOT / path).read_bytes()
            if pinned == "crlf":
                shape_ok = actual.replace(CRLF, b"\n").replace(b"\n", CRLF) == actual
            else:
                shape_ok = CRLF not in actual
            if path in dirty or not shape_ok:
                violations.append((path, _sha256(actual), pinned,
                                   "porcelain" if path in dirty else "eol-shape",
                                   actual.count(CRLF)))
        self.assertEqual(violations, [],
                         "worktree bytes are not the pinned checkout form of the blob "
                         "(content or line-ending divergence)")

    # --------------------------------------- 3. recorded digests reproduce
    def test_03_recorded_digests_reproduce_and_stale_set_is_frozen(self) -> None:
        """Every recorded digest derivable from the current blob must equal the
        live worktree digest (exit bound 1/2 at unit granularity); rows whose
        digest is derivable from NEITHER form must be exactly the documented
        pre-existing staleness allowlist (both directions, so re-signing forces
        an allowlist update)."""
        non_derivable_paths = set()
        mismatches = []
        for _, att_id, path, rec in self.rows:
            if rec not in self.derivable_recs[path]:
                # this ROW's digest matches neither checkout form of the
                # current blob: pre-existing content staleness (per-row, a
                # path may mix live and stale rows — e.g. fs_watcher)
                non_derivable_paths.add(path)
                continue
            actual = _sha256((ROOT / path).read_bytes())
            if actual != rec:
                mismatches.append((att_id, path, rec, actual))
        self.assertEqual(mismatches, [],
                         "recorded digest does not reproduce from the pinned worktree")
        self.assertEqual(non_derivable_paths, set(STALE_ALLOWLIST),
                         "stale-row set changed: update STALE_ALLOWLIST in the same change "
                         "(re-signed rows must be removed, new staleness investigated)")

    # ------------------------------------- 4. adversarial checkout matrix
    def test_04_checkout_bytes_are_config_independent_across_four_configs(self) -> None:
        """Windows autocrlf=true, Windows autocrlf=false, LF-simulation
        (Linux/CI) and autocrlf=input must all materialize byte-identical
        files for every bound path — equal to the pinned form (exit bounds
        1/7; conversion must not silently pass). An UNPINNED sentinel must
        still diverge between the configs, proving the matrix can detect a
        missing pin (rule-removal negative case)."""
        with tempfile.TemporaryDirectory(prefix="p001_matrix_") as tmp:
            tmp_path = Path(tmp)
            outputs: dict[str, dict[str, bytes]] = {}
            for label, config in CHECKOUT_CONFIGS.items():
                prefix = tmp_path / label
                _extract(self.paths, config, prefix)
                outputs[label] = {p: (prefix / p).read_bytes() for p in self.paths}
                # unpinned control file extracted under the same config
                _extract(list(UNPINNED_SENTINELS), config, prefix)
            baseline = outputs["win_autocrlf_true"]
            for label, files in outputs.items():
                for path, data in files.items():
                    self.assertEqual(
                        data, baseline[path],
                        f"{path}: checkout bytes differ between win_autocrlf_true and {label}")
            # every config must reproduce the working copy's pinned form
            # (worktree == pinned form of the canonical blob is asserted
            # independently in test_02; here worktree is the reference)
            for path in self.paths:
                self.assertEqual(
                    baseline[path], (ROOT / path).read_bytes(),
                    f"{path}: config-independent checkout bytes differ from the "
                    "pinned worktree form")
            # negative control: an UNPINNED text file must diverge between the
            # two adversarial configs — otherwise this matrix could never
            # notice a missing pin.
            sentinel = "README.md"
            a = outputs["win_autocrlf_true"][sentinel] if sentinel in outputs["win_autocrlf_true"] \
                else (tmp_path / "win_autocrlf_true" / sentinel).read_bytes()
            b = (tmp_path / "lf_sim" / sentinel).read_bytes()
            self.assertNotEqual(
                a, b,
                "unpinned sentinel produced identical bytes under autocrlf=true and LF — "
                "the adversarial matrix would be blind to missing pins on this platform")

    # ------------------------------------- 5. misconfiguration is detected
    def test_05_deliberately_misconfigured_eol_rule_is_detected(self) -> None:
        """A synthetic repo whose bound-like file has NO pin must be flagged as
        checkout-unstable by the same predicate this suite uses; adding the pin
        must make it stable (detection both ways — the negative case from the
        P0-01 adversarial list)."""
        def stable_under_configs(worktree: Path, rel: str) -> bool:
            blobs = set()
            for config in (CHECKOUT_CONFIGS["win_autocrlf_true"],
                           CHECKOUT_CONFIGS["lf_sim"]):
                prefix = worktree / f"out_{config[-1]}".replace("=", "_")
                prefix.mkdir(exist_ok=True)
                _git(*config, "checkout-index", "-f", "--prefix", str(prefix) + "/", "--",
                     rel, cwd=worktree)
                blobs.add((prefix / rel).read_bytes())
            return len(blobs) == 1

        with tempfile.TemporaryDirectory(prefix="p001_mini_") as tmp:
            repo = Path(tmp)
            _git("init", "-q", cwd=repo)
            (repo / "evidence.txt").write_bytes(b"line one\nline two\n")
            (repo / ".gitattributes").write_bytes(b"* text=auto\n")
            _git("add", "-A", cwd=repo)
            _git("-c", "user.name=p001", "-c", "user.email=p001@test",
                 "commit", "-q", "-m", "mini", cwd=repo)
            self.assertFalse(
                stable_under_configs(repo, "evidence.txt"),
                "unpinned file reported stable — misconfiguration would go undetected")
            (repo / ".gitattributes").write_bytes(b"* text=auto\nevidence.txt text eol=lf\n")
            self.assertTrue(
                stable_under_configs(repo, "evidence.txt"),
                "pinned file reported unstable — pin failed to control checkout bytes")

    # ------------------------------------- 6. historical hashes reproduce
    def test_06_historical_r5_r6_hashes_reproduce_from_their_historical_blobs(self) -> None:
        """Historical R5/R6 evidence hashes must still reproduce from their
        correct historical blobs (P0-01 adversarial list): R5 at both W1.01
        entry-HEAD anchors, R6 at HEAD. All are blob-derived, so they are
        EOL-independent by construction — this test proves the pins did not
        disturb them."""
        for anchor in R5_ANCHORS:
            self.assertEqual(
                _sha256(_blob(anchor, WAVE_PLAN)), R5_PLAN_SHA256,
                f"R5 wave-plan hash no longer reproduces at historical anchor {anchor[:12]}")
        self.assertEqual(
            _sha256(_blob("HEAD", WAVE_PLAN)), R6_PLAN_SHA256,
            "R6 wave-plan hash no longer reproduces from the HEAD blob")

    # ------------------------------------- 7. nothing unrelated normalized
    def test_07_unrelated_paths_remain_unpinned(self) -> None:
        """No repository file outside the hash-bound census may be given an EOL
        rule merely because this task ran (exit bound 6)."""
        for path in UNPINNED_SENTINELS:
            self.assertEqual(_check_eol(path), "unspecified",
                             f"{path} must stay unpinned")
        releases = _git("ls-files", "releases/").splitlines()
        self.assertTrue(releases, "no tracked releases/ files found for the -text sentinel")
        self.assertEqual(_check_attr_value("text", releases[0]), "unset",
                         "releases/** must remain -text")


    # --------------------------- 8. retired UI artifacts are gone, not silent
    def test_08_retired_ui_attestation_paths_are_absent_and_exactly_allowlisted(self) -> None:
        """X-170 removed the attested Studio/Control Center implementation
        paths. There is no worktree form left to hash, so the census must skip
        them — but only these, only while they are actually absent."""
        missing = {p for p in self.all_paths if not (ROOT / p).is_file()}
        self.assertEqual(missing, set(RETIRED_ALLOWLIST),
                         "retired attestation-bound paths changed: adding another retired "
                         "artifact needs its own explicit allowlist entry and proof")
        self.assertFalse(RETIRED_ALLOWLIST & {p for p in self.all_paths if (ROOT / p).is_file()},
                         "a retired UI path is present again without a restore decision")


if __name__ == "__main__":
    unittest.main()
