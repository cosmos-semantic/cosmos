"""LC1.22 permanent regression probe — semantic retrieval live activation.

Worker C5a (lane split DEC-2026-0927-01, coordinator directive): this module
is the LC1.22 half of the former test_retrieval_daemon_live_c5.py; LC1.23
daemon tests were handed off to worker C5b.

Focused suite — run ONLY this module:

    python -m unittest runtime.tests.test_retrieval_live_c5 -v

What is proven here (and how):

* LC1.22 retrieval/semantic live: a REAL dense round trip through the
  supported distribution mechanism (``cosmos retrieval fetch-model`` →
  ``select_embedder("auto")`` → ``hybrid-rrf``) on a fixture corpus, where
  the lexical baseline cannot retrieve the target. If no model can be
  obtained in this environment, the probe must report NOT_CONNECTED with a
  precise reason — a non-LIVE verdict is never dressed up as a pass, and a
  written config is never treated as evidence.

State self-containment (batch-verifier defect fix, 2026-09-28): this module
NEVER writes the repository's ``.cosmos/``. The durable activation fixture
is bootstrapped against TEMP roots only:

* an already-distributed local model is reused READ-ONLY (no fetch, no
  writes of any kind);
* otherwise ``activate()`` fetches ``model.onnx`` + ``tokenizer.json`` into
  a TEMP git root on demand (the real ~90 MB distribution round trip) — the
  REAL onnx inference on the REAL model remains the proof either way, and
  the suite still passes from a pristine slate.

An explicit in-test guard snapshots the repository ``.cosmos`` (rglob file
list + size + mtime_ns) before/after the live test, and a module-scope
guard does the same across ``setUpClass``/``tearDownClass`` — independent
proof, so a repo write fails THIS module even without the suite guard.

No test here calls certify()/auto_certify() or touches the obligation
ledger, and none of it touches daemon/watcher/supervisor modules (LC1.23).
"""
from __future__ import annotations

import contextlib
import shutil
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools.cosmos_retrieval import activation as AC
from tools.cosmos_retrieval import embedders
from tools.cosmos_retrieval.embedders import onnx_availability

REPO_ROOT = Path(__file__).resolve().parents[2]
GRAPH_FIXTURE = REPO_ROOT / "fixtures" / "developer" / "graph.json"
# Read-only reuse candidate only. Every WRITE this module performs goes to a
# temp root; nothing under REPO_ROOT/.cosmos is ever created or modified.
REPO_COSMOS = REPO_ROOT / ".cosmos"
REPO_MODEL_DIR = REPO_COSMOS / "retrieval-model"


def _cosmos_snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Snapshot the repository .cosmos: rglob file list + size + mtime_ns.

    Directories are included (a created/removed child changes the parent's
    mtime), reads never change mtime, so any write by this module shows up
    as a diff.
    """
    base = root / ".cosmos"
    snap: dict[str, tuple[int, int]] = {}
    if not base.exists():
        return snap
    for path in sorted(base.rglob("*")):
        try:
            st = path.stat()
        except OSError:  # vanished mid-walk: still a signal
            snap[str(path.relative_to(base))] = (-1, -1)
            continue
        snap[str(path.relative_to(base))] = (st.st_size, st.st_mtime_ns)
    return snap


def _snapshot_diff(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> str:
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
    parts = []
    if added:
        parts.append(f"created: {added[:8]}")
    if removed:
        parts.append(f"removed: {removed[:8]}")
    if changed:
        parts.append(f"modified: {changed[:8]}")
    return "; ".join(parts) or "(no key diff — nested mtime change)"


def _temp_repo(prefix: str) -> Path:
    """Temp project root, really git-initialised so retrieval resolution
    lands on the fixture itself."""
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    subprocess.run(
        ["git", "init", "-q", str(tmp)],
        check=True,
        capture_output=True,
        timeout=60,
    )
    (tmp / ".cosmos").mkdir()
    shutil.copy2(GRAPH_FIXTURE, tmp / ".cosmos" / "graph.json")
    return tmp


@contextlib.contextmanager
def _git_tmp(prefix: str):
    """Temp git root (retrieval resolve_root requires a real git work tree)."""
    root = _temp_repo(prefix)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


class RetrievalSemanticLiveC5(unittest.TestCase):
    """LC1.22: the supported semantic path, activated and live-probed."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.repo_cosmos_before = _cosmos_snapshot(REPO_ROOT)
        # Blank a leaked COSMOS_RETRIEVAL_MODEL_DIR so a batch sibling cannot
        # redirect model resolution at the repository by accident.
        import os
        from unittest import mock

        cls._envpatch = mock.patch.dict(
            os.environ, {k: v for k, v in os.environ.items() if k != embedders.MODEL_DIR_ENV}, clear=True
        )
        cls._envpatch.start()
        cls._boot_paths: list[Path] = []
        cls._boot_tmp: tempfile.TemporaryDirectory[str] | None = None

        if (REPO_MODEL_DIR / "model.onnx").is_file() and (REPO_MODEL_DIR / "tokenizer.json").is_file():
            # Read-only reuse of an already-distributed model: no fetch and
            # no repository writes of any kind.
            cls.model_dir = REPO_MODEL_DIR
            cls.model_source = "existing local model (read-only reuse)"
        else:
            # Pristine slate: bootstrap the ENTIRE fixture inside a temp root
            # (config + fetch-model destination), never against REPO_ROOT.
            cls._boot_tmp = tempfile.TemporaryDirectory(prefix="c5-activation-")
            boot_root = _temp_repo("c5-activation-root-")
            cls._boot_paths.append(Path(cls._boot_tmp.name))
            cls._boot_paths.append(boot_root)
            cls.model_dir = boot_root / ".cosmos" / "retrieval-model"
            AC.activate(boot_root, model_dir=cls.model_dir, fetch=True, timeout=240.0)
            cls.model_source = "fetched into a temp root via fetch-model"
        cls.model_ok, cls.model_reason = onnx_availability(str(cls.model_dir))
        cls.model_present = cls.model_ok

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            after = _cosmos_snapshot(REPO_ROOT)
            if after != cls.repo_cosmos_before:
                raise AssertionError(
                    "test module wrote the repository .cosmos — state must stay temp-root only: "
                    + _snapshot_diff(cls.repo_cosmos_before, after)
                )
        finally:
            cls._envpatch.stop()
            for path in reversed(cls._boot_paths):
                shutil.rmtree(path, ignore_errors=True)
            if cls._boot_tmp is not None:
                cls._boot_tmp.cleanup()

    def test_01_activation_state_never_claims_live(self):
        with _git_tmp("c5-activation-") as tmp:
            state = AC.activation_state(tmp)
            self.assertEqual(state["state"], "not-configured")
            self.assertFalse(state["onnx_ok"])
            self.assertIn("probe", state["note"])  # readiness != live
            self.assertIn("fetch-model", state["sources"]["mechanism"])

    def test_02_probe_without_model_is_not_connected_with_precise_reason(self):
        with _git_tmp("c5-nomodel-") as tmp:
            empty = tmp / "empty-model"
            empty.mkdir()
            report = AC.probe(tmp, model_dir=empty, allow_fetch=False)
            self.assertEqual(report["state"], "NOT_CONNECTED", report)
            self.assertTrue(report["reason"])
            self.assertIn("fetch-model", report["reason"])
            # honesty: no LIVE claim without a model round trip
            self.assertNotIn("LIVE", report["reason"])

    def test_03_live_semantic_round_trip_on_fixture_corpus(self):
        guard_before = _cosmos_snapshot(REPO_ROOT)
        with _git_tmp("c5-probe-") as tmp:
            report = AC.probe(
                tmp,
                model_dir=str(self.model_dir) if self.model_present else None,
                allow_fetch=False,  # bootstrap already happened; never fetch from here
                timeout=240.0,
            )
        if not self.model_present and report["state"] != "LIVE":
            # Honest degradation: this environment could not distribute a
            # model. The verdict must be precise, never a dressed-up pass.
            self.assertIn(report["state"], ("NOT_CONNECTED", "DEGRADED", "UNKNOWN"), report)
            self.assertTrue(report["reason"], report)
            self.skipTest(
                f"model unavailable here — probe honestly reported {report['state']}: "
                f"{report['reason']} (bootstrap source: {self.model_source})"
            )

        self.assertEqual(report["state"], "LIVE", report)
        checks = report["checks"]
        self.assertTrue(checks["dense_build"], checks)
        self.assertTrue(checks["hybrid_backend"], checks)
        self.assertTrue(checks["dense_top1_is_target"], checks)
        self.assertTrue(checks["lexical_isolated"], checks)
        evidence = report["evidence"]
        # real inference artifacts: model bytes + digest + both rankings
        self.assertGreater(evidence["model_bytes"], 1024 * 1024)
        self.assertEqual(len(evidence["model_sha256"]), 64)
        self.assertEqual(evidence["dense"]["top1"], AC.PROBE_EXPECTED)
        self.assertTrue(evidence["dense"]["backend"].startswith("hybrid-rrf"), evidence["dense"])
        self.assertNotEqual(evidence["lexical_baseline"]["top1"], AC.PROBE_EXPECTED)
        self.assertIn("fetch-model", report["mechanism"])

        # Explicit in-test pollution proof: the LIVE round trip must not have
        # written a single byte under the repository's .cosmos.
        guard_after = _cosmos_snapshot(REPO_ROOT)
        self.assertEqual(
            guard_before,
            guard_after,
            "live probe wrote the repository .cosmos: " + _snapshot_diff(guard_before, guard_after),
        )

    def test_04_build_auto_activates_dense_through_activation_config(self):
        if not self.model_present:
            self.skipTest(f"no local ONNX model to activate: {self.model_reason}")
        from runtime.tests._retrieval_fixtures import make_repo

        with tempfile.TemporaryDirectory(prefix="c5-wiring-") as tmp:
            root = make_repo(tmp, name="repo")
            AC.save_config(root, {"schema": AC.CONFIG_SCHEMA, "embedder_preference": "auto",
                                  "model_dir": str(self.model_dir), "activated_at": "test"})
            from tools.cosmos_retrieval.index import build_index, search

            build = build_index(root)  # no --model-dir, no env: config only
            self.assertEqual(build["embedder"]["kind"], "dense", build["selection"])
            self.assertEqual(build["selection"]["requested"], "auto")
            result = search(root, "check runner receipt verification", limit=3)
            self.assertTrue(
                result["backend"]["retrieval_backend"].startswith("hybrid-rrf"), result["backend"]
            )

    def test_05_activate_check_cli_is_readonly_and_honest(self):
        import io

        from tools.cosmos_retrieval.cli import main as retrieval_main

        with _git_tmp("c5-check-") as tmp:
            config = tmp / ".cosmos" / "retrieval" / "config.json"
            sink = io.StringIO()
            with contextlib.redirect_stdout(sink):
                rc = retrieval_main(["activate", "--check", "--root", str(tmp), "--json"])
            self.assertEqual(rc, 2)  # not-configured is not success
            self.assertFalse(config.exists(), "activate --check must write nothing")


if __name__ == "__main__":
    unittest.main()
