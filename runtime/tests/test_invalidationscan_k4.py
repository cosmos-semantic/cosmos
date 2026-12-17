"""LC1.14 focused tests — production entry point: ``scan_and_reopen`` + CLI + triggers.

Sole-owner test file for worker K4's scan surface (O2/F4: ``reopen_decision``
existed but had no production caller). Run ONLY this module::

    python -m unittest runtime.tests.test_invalidationscan_k4 -v

What is proven here, at the entry-point level:

* stale attestation discovered -> reopen decision reported (and it agrees
  exactly with the direct ``reopen_decision`` call);
* clean state -> zero reopens, zero errors;
* cited receipts are cross-bound (congruent stays clean, mismatch reopens);
* unreadable evidence (corrupt attestation JSON, missing live evidence,
  unciteable receipt) -> reported as ``errors`` and/or fail-closed reopen
  reasons, never a crash;
* determinism: same inputs -> byte-identical report;
* **durable write only through the K3 path**: with a stand-in K3 API the
  delegate call is exercised (sentinel ledger byte-identical); with the
  now-live real API — ``reopen(root, obligation_id, reason)``, launch
  merge ``2df8fa7`` — the end-to-end proof runs: a corrupt fixture
  ledger fail-closes untouched, a chain-valid fixture ledger gets a
  chain-valid REOPENED event appended (replay: OPEN);
* **never touches the real repo**: an ``io.open``/``builtins.open``/``subprocess``
  spy proves the scan opens nothing under the real repository; a clean scan
  writes nothing anywhere (a stale scan's ONLY write is the commissioned
  best-effort ``.cosmos/triggers/`` firing record, fixture-local — see
  ``ImpactTriggerTests``), and it only ever runs read-only git in the fixture;
* CLI exit contract (0 clean / 1 pending / 2 errors), ``--json`` report,
  ``--apply`` fail-closed reporting through the live K3 API, and
  script-mode invocation
  (``python tools/cosmos_cert_invalidation.py scan --root ...``);
* the bounded background wrapper never raises and reports its unscanned
  remainder fail-closed.

Discipline (same as the sibling K4 suite): every fixture is a throwaway
git repository inside the test's own temp directory; ``--apply`` is only
ever run against those temp fixtures — never against the real repository;
no certify() call, no signing, no ledger write, no self-certification.
"""
from __future__ import annotations

import contextlib
import io
import inspect
import json
import os
from tools import cosmos_proc as subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

import tools.cosmos_cert_invalidation as ci
import tools.cosmos_obligations as obl
from runtime.tests.test_cert_invalidation_k4 import _RepoFixture, _run_git

OID = "OBL-TEST-K4-LC1.14"          # clean baseline attestation (sibling fixture default)
OID_B = "OBL-TEST-K4-B"             # second attestation (scan multiplicity / budget)
OID_CORRUPT = "OBL-TEST-K4-CORRUPT"  # corrupt attestation file
RECEIPT_ID = "chk-abababababababababab"   # chk-<20 hex>, as certify() requires
REAL_ROOT = Path(ci.__file__).resolve().parents[1]   # the real repository (worktree) root
GIT_READ_ONLY_VERBS = frozenset({
    "rev-parse", "merge-base", "log", "diff", "show", "cat-file", "ls-files", "status",
})


class ScanRepo(_RepoFixture):
    """Sibling K4 fixture + scan-specific helpers (receipts, ledger sentinel)."""

    def add_attestation(self, obligation_id: str, **kwargs) -> Path:
        return self.install(self.build_attestation(obligation_id=obligation_id, **kwargs),
                            name=obligation_id)

    def write_receipt(self, receipt_id: str, commit: str, tree: str) -> Path:
        path = self.repo / ci.DURABLE_RECEIPTS_RELATIVE / f"{receipt_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schema": "cosmos.check-receipt/1",
            "receipt_id": receipt_id,
            "gate_verdict": "PASS",
            "target": {"commit": commit, "tree": tree},
        }, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def commit_paths(self, message: str, *rels: str) -> str:
        """Commit ONLY the given repository-relative paths.

        Carrier commits must stay exact: never ``add -A`` (that would sweep
        unrelated fixture state into the audited ``subject..HEAD`` diff).
        """
        for rel in rels:
            _run_git(self.repo, "add", rel)
        _run_git(self.repo, "commit", "-q", "-m", message)
        return self.head()

    def write_open_certified_ledger(self, obligation_id: str) -> bytes:
        """A VALID chain-ledger fixture: OPENED + CERTIFIED closure.

        Built through K3's own append machinery (schema and hash chain are
        K3-owned; this fixture only fixes the starting state: a certified
        obligation that LC1.14 invalidation must durably reopen).
        """
        import tools.cosmos_obligations as obl_local
        path = self.repo / "governance" / "obligations" / "ledger.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)  # replace any prior fixture ledger
        obl_local._append_events(self.repo, [
            {"event": "OPENED", "ts": "2026-09-27T12:00:00+00:00",
             "obligation_id": obligation_id, "namespace": "LAUNCH",
             "local_id": "LC1.14", "kind": "work-unit"},
            {"event": "CERTIFIED", "ts": "2026-09-27T12:00:01+00:00",
             "obligation_id": obligation_id,
             "evidence": {"type": "check-receipt", "receipt_id": "chk-" + "0" * 20,
                          "receipt_digest": "sha256:" + "0" * 64,
                          "gate_verdict": "PASS"}},
        ])
        return path.read_bytes()

    def write_ledger_sentinel(self) -> bytes:
        """A fixture ledger that must survive every scan byte-for-byte."""
        path = self.repo / "governance" / "obligations" / "ledger.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = b"SENTINEL-k4-no-ledger-write-without-k3-path\n"
        path.write_bytes(payload)
        return payload

    def ledger_bytes(self) -> bytes:
        return (self.repo / "governance" / "obligations" / "ledger.jsonl").read_bytes()


class ScanTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = ScanRepo()
        self.addCleanup(self.fx.cleanup)
        self.fx.add_attestation(OID)
        self.observed = self.fx.default_observed()
        self.now = self.fx.moment

    def scan(self, **kwargs):
        kwargs.setdefault("observed", self.observed)
        kwargs.setdefault("now", self.now)
        return ci.scan_and_reopen(self.fx.repo, **kwargs)


# ---------------------------------------------------------------------------
# 1. Scan decisions: clean / stale / receipts / unreadable evidence
# ---------------------------------------------------------------------------


class ScanDecisionTests(ScanTestBase):
    def test_clean_state_reports_zero_reopens(self):
        report = self.scan()
        self.assertEqual(report["schema"], ci.SCAN_SCHEMA)
        self.assertEqual(report["scanned"], 1)
        self.assertEqual(report["clean"], 1)
        self.assertEqual(report["reopen"], [])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["apply"]["requested"], False)

    def test_stale_attestation_reports_reopen_decision(self):
        # The bound configuration drifts after certification.
        self.fx.write("config/app.json", '{"mode": "loose"}\n')
        report = self.scan()

        self.assertEqual(report["scanned"], 1)
        self.assertEqual(report["clean"], 0)
        self.assertEqual(len(report["reopen"]), 1)
        entry = report["reopen"][0]
        self.assertEqual(entry["obligation_id"], OID)
        self.assertTrue(entry["reasons"], "a reopen decision must carry reasons")
        self.assertTrue(entry["reasons"][0].startswith("dependency '"), entry["reasons"][0])
        self.assertIn("app.json", entry["reasons"][0])
        self.assertEqual(report["errors"], [])

        # The report agrees exactly with the direct decision API (O2: the
        # decision is now produced by a production caller, not only tests).
        direct = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertTrue(direct["reopen"])
        self.assertEqual(entry["reasons"][0], direct["reason"])

    def test_cited_congruent_receipt_stays_clean(self):
        attestation = self.fx.build_attestation(obligation_id=OID)
        attestation["receipt_ref"] = RECEIPT_ID
        self.fx.install(attestation, name=OID)
        self.fx.write_receipt(RECEIPT_ID, commit=self.fx.head(), tree=self.fx.tree_of(self.fx.head()))

        report = self.scan()
        self.assertEqual(report["scanned"], 1)
        self.assertEqual(report["reopen"], [])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["clean"], 1)

    def test_cited_receipt_mismatch_reports_reopen(self):
        attestation = self.fx.build_attestation(obligation_id=OID)
        attestation["receipt_ref"] = RECEIPT_ID
        self.fx.install(attestation, name=OID)
        # The cited receipt binds a different artifact than the attestation.
        self.fx.write_receipt(RECEIPT_ID, commit="a" * 40, tree="b" * 40)

        report = self.scan()
        self.assertEqual(len(report["reopen"]), 1)
        entry = report["reopen"][0]
        self.assertEqual(entry["obligation_id"], OID)
        receipt_reasons = [r for r in entry["reasons"] if r.startswith("dependency 'receipt': ")]
        self.assertTrue(receipt_reasons, entry["reasons"])
        self.assertIn("receipt binds commit", receipt_reasons[0])

    def test_unreadable_attestation_is_error_and_fail_closed_reopen(self):
        corrupt = self.fx.attestation_dir / f"{OID_CORRUPT}.json"
        corrupt.write_text("{ this is not json", encoding="utf-8")

        report = self.scan()  # must not raise
        self.assertEqual(report["scanned"], 2)

        attestation_errors = [e for e in report["errors"] if e["obligation_id"] == OID_CORRUPT]
        self.assertEqual(len(attestation_errors), 1)
        self.assertEqual(attestation_errors[0]["stage"], "attestation")
        self.assertIn("unreadable", attestation_errors[0]["error"])

        # Fail-closed: the corrupt attestation is ALSO reported for reopen...
        reopen_ids = [entry["obligation_id"] for entry in report["reopen"]]
        self.assertIn(OID_CORRUPT, reopen_ids)
        corrupt_entry = next(e for e in report["reopen"] if e["obligation_id"] == OID_CORRUPT)
        self.assertTrue(corrupt_entry["reasons"][0].startswith("dependency 'attestation': "),
                        corrupt_entry["reasons"][0])
        # ...while the congruent attestation stays clean.
        self.assertNotIn(OID, reopen_ids)
        self.assertEqual(report["clean"], 1)

    def test_missing_live_evidence_reports_reopen_not_error(self):
        (self.fx.repo / "evidence" / "live-result.json").unlink()

        report = self.scan()  # must not raise
        self.assertEqual(report["errors"], [])
        self.assertEqual(len(report["reopen"]), 1)
        entry = report["reopen"][0]
        self.assertEqual(entry["obligation_id"], OID)
        self.assertTrue(entry["reasons"][0].startswith("dependency 'evidence': "),
                        entry["reasons"][0])

    def test_unreadable_cited_receipt_is_error_and_fail_closed_reopen(self):
        attestation = self.fx.build_attestation(obligation_id=OID)
        attestation["receipt_ref"] = RECEIPT_ID  # cited, but the file is never written
        self.fx.install(attestation, name=OID)

        report = self.scan()  # must not raise
        receipt_errors = [e for e in report["errors"] if e["stage"] == "receipt"]
        self.assertEqual(len(receipt_errors), 1)
        self.assertEqual(receipt_errors[0]["obligation_id"], OID)
        self.assertIn("not found", receipt_errors[0]["error"])

        # A declared-but-unreadable receipt may never be silently skipped.
        self.assertEqual(len(report["reopen"]), 1)
        entry = report["reopen"][0]
        self.assertTrue(any(r.startswith("dependency 'receipt': ") for r in entry["reasons"]),
                        entry["reasons"])

    def test_scan_is_deterministic(self):
        self.fx.write("config/app.json", '{"mode": "loose"}\n')  # one stale, for substance
        first = self.scan()
        second = self.scan()
        self.assertEqual(first, second)
        # Deterministic ordering: one reopen, stable obligation id and reason.
        self.assertEqual([e["obligation_id"] for e in first["reopen"]],
                         [e["obligation_id"] for e in second["reopen"]])


# ---------------------------------------------------------------------------
# 2. Ledger discipline + K3 delegation path
# ---------------------------------------------------------------------------


class LedgerDisciplineTests(ScanTestBase):
    def test_current_kernel_exposes_public_reopen_api(self):
        """K3 handoff COMPLETE: the durable reopen path is live on launch.

        The LC1.14 -> LC1.13 handoff (``K3_REOPEN_HANDOFF``) landed with
        the K3 remediation merge ``2df8fa7``: ``tools.cosmos_obligations``
        exposes ``reopen(root, obligation_id, reason)``, so
        ``scan_and_reopen(..., apply=True)`` writes durably through K3's
        API — the end-to-end apply proof depends on exactly this probe.
        """
        function, note = ci._resolve_reopen_api()
        self.assertIsNotNone(
            function,
            "tools.cosmos_obligations.reopen is live on launch (merge 2df8fa7); "
            f"the probe must resolve it (probe note: {note!r})",
        )
        self.assertIn("reopen", note)
        self.assertEqual(function.__module__, "tools.cosmos_obligations")
        self.assertTrue(ci._bind_reopen_signature(function))
        self.assertEqual(
            list(inspect.signature(function).parameters),
            ["root", "obligation_id", "reason"],
        )

    def test_no_ledger_write_without_k3_path(self):
        sentinel = self.fx.write_ledger_sentinel()
        self.fx.write("config/app.json", '{"mode": "loose"}\n')  # something to apply

        with mock.patch.object(ci, "_resolve_reopen_api",
                               return_value=(None, "test: no K3 reopen API")):
            report = self.scan(apply=True)

        # Decisions reported, durable write refused and surfaced.
        self.assertTrue(report["apply"]["requested"])
        self.assertEqual(report["apply"]["applied"], [])
        self.assertFalse(report["ledger"]["available"])
        apply_errors = [e for e in report["errors"] if e["stage"] == "apply"]
        self.assertEqual(len(apply_errors), 1)
        self.assertIn("no public reopen API", apply_errors[0]["error"])
        self.assertEqual(report["apply"]["detail"], ci.K3_REOPEN_HANDOFF)
        self.assertEqual(len(report["reopen"]), 1)

        # The ledger was never opened for writing — byte-identical sentinel.
        self.assertEqual(self.fx.ledger_bytes(), sentinel)

    def test_apply_delegates_to_k3_api_when_available(self):
        sentinel = self.fx.write_ledger_sentinel()
        self.fx.write("config/app.json", '{"mode": "loose"}\n')
        calls: list[tuple] = []

        def stand_in_reopen(root, obligation_id, reason):
            calls.append((Path(root), obligation_id, reason))
            return {"obligation_id": obligation_id, "state": "REOPENED"}

        with mock.patch.object(ci, "_resolve_reopen_api",
                               return_value=(stand_in_reopen, "tools.cosmos_obligations.reopen")):
            report = self.scan(apply=True)

        # The K3-owned API is called exactly once, with the documented contract.
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], self.fx.repo)
        self.assertEqual(calls[0][1], OID)
        self.assertTrue(calls[0][2].startswith("dependency '"), calls[0][2])

        self.assertEqual([e["obligation_id"] for e in report["apply"]["applied"]], [OID])
        self.assertEqual(report["errors"], [])
        self.assertIn("applied 1/1", report["apply"]["detail"])
        # ...and this module still never wrote the ledger itself.
        self.assertEqual(self.fx.ledger_bytes(), sentinel)

    def test_apply_failure_is_nonfatal(self):
        sentinel = self.fx.write_ledger_sentinel()
        self.fx.write("config/app.json", '{"mode": "loose"}\n')

        def sealed(root, obligation_id, reason):
            raise RuntimeError("ledger sealed by K3")

        with mock.patch.object(ci, "_resolve_reopen_api",
                               return_value=(sealed, "tools.cosmos_obligations.reopen")):
            report = self.scan(apply=True)  # must not raise

        self.assertEqual(len(report["reopen"]), 1)  # decision still reported
        self.assertEqual(report["apply"]["applied"], [])
        apply_errors = [e for e in report["errors"] if e["stage"] == "apply"]
        self.assertEqual(len(apply_errors), 1)
        self.assertIn("ledger sealed by K3", apply_errors[0]["error"])
        self.assertEqual(self.fx.ledger_bytes(), sentinel)


# ---------------------------------------------------------------------------
# 3. Never touches the real repo (I/O + git spy)
# ---------------------------------------------------------------------------


class ReadOnlyDisciplineTests(ScanTestBase):
    def test_scan_opens_nothing_in_real_repo_and_writes_nothing(self):
        ci._resolve_reopen_api()  # warm the module cache: no import-time file opens mid-scan

        real_open = io.open
        opened: list[tuple[str, str]] = []
        ran: list[list[str]] = []
        # Ignore background daemon threads already alive from earlier modules in
        # full unittest discovery (for example, test_cosmos_watchdog's _observe_forever).
        preexisting_threads = {t.ident for t in threading.enumerate() if t.ident != threading.get_ident()}

        def spy_open(file, mode="r", *args, **kwargs):
            if threading.get_ident() not in preexisting_threads and isinstance(file, (str, os.PathLike)):
                opened.append((os.fspath(file), str(mode)))
            return real_open(file, mode, *args, **kwargs)

        def spy_run(*args, **kwargs):
            if threading.get_ident() not in preexisting_threads:
                argv = args[0] if args else kwargs.get("args")
                ran.append([str(item) for item in argv])
            return real_subprocess_run(*args, **kwargs)

        real_subprocess_run = subprocess._sp.run
        with mock.patch("io.open", spy_open), mock.patch("builtins.open", spy_open), \
                mock.patch.object(subprocess._sp, "run", spy_run), \
                mock.patch.object(ci, "_resolve_reopen_api",
                                  return_value=(None, "test: no K3 reopen API")):
            read_only = self.scan()
            applied = self.scan(apply=True)  # apply on a temp fixture, no K3 path: still no writes

        # The spy actually observed the fixture reads (not vacuously green).
        self.assertTrue(opened, "the scan should read the fixture attestation files")
        fixture_root = Path(self.fx.tmp.name).resolve()

        for path_str, mode in opened:
            opened_path = Path(path_str)
            resolved = opened_path.resolve() if opened_path.is_absolute() else opened_path
            # Nothing outside the throwaway fixture is opened — the real
            # repository (this checkout) is never read OR written by a scan.
            self.assertTrue(
                resolved.is_relative_to(fixture_root),
                f"scan opened {path_str!r} (mode {mode!r}) outside the temp fixture",
            )
            self.assertFalse(
                any(char in mode for char in "wax+"),
                f"scan opened {path_str!r} for writing (mode {mode!r}) — scans are read-only",
            )

        self.assertEqual(read_only["errors"], [])
        self.assertEqual(applied["errors"], [])  # no K3 API + nothing to apply -> no error

        # git: only read-only verbs, always inside the fixture root.
        self.assertTrue(ran, "the scan should run read-only git probes against the fixture")
        for argv in ran:
            self.assertEqual(argv[0], "git", argv)
            self.assertIn("-C", argv, argv)
            git_root = Path(argv[argv.index("-C") + 1]).resolve()
            self.assertTrue(git_root.is_relative_to(fixture_root),
                            f"git ran against {git_root} — outside the temp fixture")
            verb = argv[argv.index("-C") + 2]
            self.assertIn(verb, GIT_READ_ONLY_VERBS, f"non-read-only git verb: {argv}")


# ---------------------------------------------------------------------------
# 4. Bounded background wrapper (trigger contract)
# ---------------------------------------------------------------------------


class BoundedJobTests(ScanTestBase):
    def test_time_budget_reports_unscanned_fail_closed(self):
        report = ci.scan_and_reopen(self.fx.repo, observed=self.observed, now=self.now,
                                    budget_seconds=0)
        self.assertEqual(report["scanned"], 0)
        self.assertEqual(report["reopen"], [])
        budget_errors = [e for e in report["errors"] if e["stage"] == "budget"]
        self.assertEqual(len(budget_errors), 1)
        self.assertIn("fail-closed", budget_errors[0]["error"])

    def test_attestation_cap_reports_unscanned_fail_closed(self):
        self.fx.add_attestation(OID_B)
        report = ci.scan_and_reopen(self.fx.repo, observed=self.observed, now=self.now,
                                    max_attestations=1)
        self.assertEqual(report["scanned"], 1)
        budget_errors = [e for e in report["errors"] if e["stage"] == "budget"]
        self.assertEqual(len(budget_errors), 1)
        self.assertIn("max_attestations=1", budget_errors[0]["error"])
        self.assertIn(OID, budget_errors[0]["error"])  # names what was left unscanned

    def test_bounded_job_returns_report_and_never_raises(self):
        result = ci.bounded_scan_job(self.fx.repo, observed=self.observed, now=self.now)
        self.assertTrue(result["ok"], result["error"])
        self.assertIsNone(result["error"])
        self.assertEqual(result["report"]["scanned"], 1)
        self.assertIsInstance(result["elapsed_seconds"], float)

    def test_bounded_job_is_nonfatal_on_internal_failure(self):
        with mock.patch.object(ci, "scan_and_reopen", side_effect=RuntimeError("boom")):
            result = ci.bounded_scan_job(self.fx.repo)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["report"])
        self.assertIn("boom", result["error"])
        self.assertIn("failed closed", result["error"])


# ---------------------------------------------------------------------------
# 5. CLI surface
# ---------------------------------------------------------------------------


class CliTests(ScanTestBase):
    def run_cli(self, *args: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = ci.main(["scan", "--observed", str(self.observed_file()), *args])
        return code, buffer.getvalue()

    def observed_file(self) -> Path:
        """Live observations on disk, as a trigger lane would hand them over."""
        path = self.fx.root / "observed.json"
        path.write_text(json.dumps(self.observed), encoding="utf-8")
        return path

    def test_cli_exit_codes_clean_pending_errors(self):
        # clean -> 0
        code, out = self.run_cli("--root", str(self.fx.repo))
        self.assertEqual(code, 0)
        self.assertIn("scanned: 1", out)
        self.assertIn("reopen: 0", out)

        # stale -> 1 with the decision printed
        self.fx.write("config/app.json", '{"mode": "loose"}\n')
        code, out = self.run_cli("--root", str(self.fx.repo))
        self.assertEqual(code, 1)
        self.assertIn(f"REOPEN {OID}:", out)
        self.assertIn("dependency 'activation'", out)

        # corrupt evidence -> 2 (errors dominate pending reopens)
        corrupt = self.fx.attestation_dir / f"{OID_CORRUPT}.json"
        corrupt.write_text("{ not json", encoding="utf-8")
        code, out = self.run_cli("--root", str(self.fx.repo))
        self.assertEqual(code, 2)
        self.assertIn(f"ERROR [attestation] {OID_CORRUPT}:", out)

    def test_cli_without_observed_fails_closed_but_reports(self):
        # No --observed: the declared probe binding cannot be proven, so the
        # report says reopen (fail-closed) instead of silently passing.
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = ci.main(["scan", "--root", str(self.fx.repo)])
        self.assertEqual(code, 1)
        self.assertIn("probe", buffer.getvalue())

    def test_cli_json_report(self):
        self.fx.write("config/app.json", '{"mode": "loose"}\n')
        code, out = self.run_cli("--root", str(self.fx.repo), "--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["schema"], ci.SCAN_SCHEMA)
        self.assertEqual(report["scanned"], 1)
        self.assertEqual([e["obligation_id"] for e in report["reopen"]], [OID])
        # K3 handoff live (merge 2df8fa7): the durable reopen API resolves
        # on this tree; this read-only run reports it without applying.
        self.assertTrue(report["ledger"]["available"])
        self.assertEqual(report["ledger"]["api"], "tools.cosmos_obligations.reopen")
        self.assertEqual(report["ledger"]["note"], "tools.cosmos_obligations.reopen")
        self.assertFalse(report["apply"]["requested"])
        self.assertEqual(report["apply"]["applied"], [])

    def test_cli_unreadable_observed_file_is_error_not_crash(self):
        missing = self.fx.root / "no-such-observed.json"
        out_buffer, err_buffer = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buffer), contextlib.redirect_stderr(err_buffer):
            code = ci.main(["scan", "--root", str(self.fx.repo), "--observed", str(missing)])
        self.assertEqual(code, 2)
        self.assertEqual(out_buffer.getvalue(), "")  # no report, no traceback
        self.assertIn("--observed file unreadable", err_buffer.getvalue())

    def test_apply_via_k3_api_fail_closed_then_end_to_end(self):
        # Phase 1 — corrupt fixture ledger: K3's live API fail-closes and
        # nothing is written (scan reports 0 applied + an apply-stage error).
        sentinel = self.fx.write_ledger_sentinel()
        self.fx.write("config/app.json", '{"mode": "loose"}\n')

        code, out = self.run_cli("--root", str(self.fx.repo), "--apply")

        self.assertEqual(code, 2)  # apply errors dominate pending reopens
        self.assertIn("durable reopen API: tools.cosmos_obligations.reopen", out)
        self.assertIn("apply: requested, 0 applied", out)
        self.assertIn("ERROR [apply]", out)
        self.assertIn("ObligationError: obligation ledger integrity check failed", out)
        self.assertIn("refusing to continue (fail-closed)", out)
        # K3 refused the malformed ledger; it is untouched byte-for-byte.
        self.assertEqual(self.fx.ledger_bytes(), sentinel)

        # Phase 2 — VALID fixture ledger: the end-to-end positive proof.
        # scan_and_reopen(apply=True) -> K3's real API appends a chain-valid
        # REOPENED event, replay shows OPEN, the report shows applied: 1.
        self.fx.write_open_certified_ledger(OID)
        report = ci.scan_and_reopen(
            self.fx.repo, observed=self.observed, now=self.now, apply=True
        )

        self.assertEqual(report["errors"], [])
        self.assertEqual(report["ledger"]["api"], "tools.cosmos_obligations.reopen")
        self.assertTrue(report["ledger"]["available"])
        self.assertEqual([e["obligation_id"] for e in report["apply"]["applied"]], [OID])
        self.assertIn("applied 1/1", report["apply"]["detail"])
        self.assertIs(report["apply"]["applied"][0]["result"]["reopened"], True)
        self.assertEqual(report["apply"]["applied"][0]["result"]["state"], "OPEN")

        # the durable event: appended via K3's API, hash chain still valid
        events = obl.read_events(self.fx.repo)
        self.assertEqual([e["event"] for e in events], ["OPENED", "CERTIFIED", "REOPENED"])
        self.assertEqual(events[-1]["obligation_id"], OID)
        self.assertTrue(
            events[-1]["reason"].startswith("dependency 'activation': "),
            events[-1]["reason"],
        )
        self.assertTrue(obl.verify_ledger(self.fx.repo)["chain_valid"])

        # replay: closure cleared — OPEN, never presented as CERTIFIED
        registry = obl.load_registry(self.fx.repo)
        self.assertIsNone(registry[OID].closure)
        self.assertEqual(registry[OID].state, obl.OPEN)

    def test_script_mode_entry_point(self):
        script = REAL_ROOT / "tools" / "cosmos_cert_invalidation.py"
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        proc = subprocess.run(
            [sys.executable, str(script), "scan", "--root", str(self.fx.repo),
             "--observed", str(self.observed_file()), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(REAL_ROOT), env=env, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["schema"], ci.SCAN_SCHEMA)
        self.assertEqual(report["scanned"], 1)
        self.assertEqual(report["reopen"], [])
        self.assertEqual(report["errors"], [])


# ---------------------------------------------------------------------------
# 6. Subject vs carrier (LC1.14 correction — self-invalidating loop)
# ---------------------------------------------------------------------------


class SubjectCarrierTests(ScanTestBase):
    """The canonical three-state proof at the production entry point.

    State A (subject == HEAD) is the sibling suite's clean baseline; here
    the carrier advance (B) and the material change (C) run through
    ``scan_and_reopen`` exactly as the trigger lanes will.
    """

    def test_state_b_carrier_commit_scan_reports_clean_and_names_subject(self):
        subject = self.fx.head()
        attestation = self.fx.build_attestation(obligation_id=OID)
        attestation["receipt_ref"] = RECEIPT_ID
        self.fx.install(attestation, name=OID)
        self.fx.write_receipt(RECEIPT_ID, commit=subject, tree=self.fx.tree_of(subject))
        self.fx.write_open_certified_ledger(OID)  # valid chain via K3's _append_events

        # Commit ONLY the three admissible metadata families.
        head = self.fx.commit_paths(
            "certification metadata carrier",
            f"{ci.ATTESTATIONS_RELATIVE.as_posix()}/{OID}.json",
            f"{ci.DURABLE_RECEIPTS_RELATIVE.as_posix()}/{RECEIPT_ID}.json",
            "governance/obligations/ledger.jsonl",
        )
        self.assertNotEqual(head, subject)  # HEAD really advanced
        changed = _run_git(self.fx.repo, "diff", "--name-only", subject, head).splitlines()
        self.assertTrue(changed)
        for path in changed:
            self.assertTrue(ci._is_carrier_path(path), path)

        # NOT commit-changed: the scan is clean, nothing reopens.
        report = self.scan()
        self.assertEqual(report["scanned"], 1)
        self.assertEqual(report["clean"], 1)
        self.assertEqual(report["reopen"], [])
        self.assertEqual(report["errors"], [])

        # evidence still names the SUBJECT (not HEAD) as the certified artifact
        identity = ci.certification_dependency_identity(self.fx.repo, OID)
        self.assertEqual(identity["commit_sha"], subject)
        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], False)
        self.assertIn(subject[:12], decision["reason"])

    def test_state_c_material_commit_reopens_and_reblocks(self):
        subject = self.fx.head()
        self.fx.write_open_certified_ledger(OID)  # valid ledger for the durable reopen
        self.fx.write("config/app.json", '{"mode": "loose"}\n')
        head = self.fx.commit_paths("flip config past the certified state", "config/app.json")
        self.assertNotEqual(head, subject)

        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["commit-changed", "activation-path-changed"])

        report = self.scan(apply=True)
        self.assertEqual(report["errors"], [])
        self.assertEqual(len(report["reopen"]), 1)
        entry = report["reopen"][0]
        self.assertEqual(entry["obligation_id"], OID)
        commit_reasons = [r for r in entry["reasons"] if r.startswith("dependency 'commit': ")]
        self.assertEqual(len(commit_reasons), 1, entry["reasons"])
        self.assertIn("config/app.json", commit_reasons[0])  # offending material path
        self.assertIn(subject[:12], commit_reasons[0])        # subject named
        self.assertIn(head[:12], commit_reasons[0])           # observed HEAD named
        self.assertTrue(
            any(r.startswith("dependency 'activation': ") for r in entry["reasons"]),
            entry["reasons"],
        )
        self.assertEqual([e["obligation_id"] for e in report["apply"]["applied"]], [OID])

        # durable reopen via K3's API -> wave re-block (fixture): the
        # obligation is unresolved again and nothing presents it as CERTIFIED.
        events = obl.read_events(self.fx.repo)
        self.assertEqual(events[-1]["event"], "REOPENED")
        self.assertTrue(obl.verify_ledger(self.fx.repo)["chain_valid"])
        registry = obl.load_registry(self.fx.repo)
        self.assertIsNone(registry[OID].closure)
        self.assertEqual(registry[OID].state, obl.OPEN)
        self.assertNotEqual(registry[OID].state, obl.CERTIFIED)


# ---------------------------------------------------------------------------
# 7. Invalidation -> decision-lineage impact firing (LC1.33 G3 handoff)
# ---------------------------------------------------------------------------


class ImpactTriggerTests(ScanTestBase):
    """The commissioned production path fires ``effect:invalidation-impact``.

    LP3 handoff row "Decision lineage & invalidation impact": the write site
    is ``tools/cosmos_lineage.py::impact_of_invalidation``; the automatic
    dispatch source is K4's ``scan_and_reopen``/``bounded_scan_job``. The
    record lands in ``.cosmos/triggers/<capability>.jsonl`` inside the
    SCANNED ROOT (fixture-local in tests — the real repo is never written).
    """

    TRIGGER_FILE = ".cosmos/triggers/decision-lineage-invalidation-impact.jsonl"

    def trigger_records(self) -> list[dict]:
        path = self.fx.repo / self.TRIGGER_FILE
        if not path.is_file():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_real_invalidationscan_fires_impact_record_with_head_sha(self):
        # Production path only: a stale bound config -> reopen decision ->
        # scan_and_reopen dispatches impact_of_invalidation automatically
        # (no test-side call of the lineage write site).
        self.fx.write("config/app.json", '{"mode": "loose"}\n')
        report = self.scan()
        self.assertEqual(len(report["reopen"]), 1)

        records = self.trigger_records()
        self.assertEqual(len(records), 1)  # one record per real computation
        record = records[0]
        self.assertEqual(record["schema"], "cosmos.trigger-record/1")
        self.assertEqual(record["capability"], "decision-lineage-invalidation-impact")
        self.assertEqual(record["trigger"], "effect:invalidation-impact")
        self.assertEqual(record["result"], "impact-computed")
        self.assertEqual(record["source"], "tools/cosmos_lineage.py impact_of_invalidation")
        # head_sha machine-matches the repository HEAD at fire time
        self.assertEqual(record["head_sha"], self.fx.head())
        # detail quotes the invalidated entity and the impact counts
        self.assertEqual(record["detail"]["claim_ref"], OID)
        self.assertEqual(record["detail"]["affected_decisions"], 0)
        self.assertEqual(record["detail"]["affected_tasks"], 0)
        self.assertTrue(record["ts"])

    def test_clean_scan_fires_no_impact_record(self):
        report = self.scan()
        self.assertEqual(report["reopen"], [])
        self.assertEqual(self.trigger_records(), [])  # no invalidation -> no firing

    def test_impact_write_site_fires_directly_and_never_raises(self):
        # The real write site itself (tools/cosmos_lineage.py), independent
        # of the scan: one record per computation, append-only, best-effort.
        from tools.cosmos_lineage import impact_of_invalidation

        result = impact_of_invalidation("claim:k4-not-recorded", root=self.fx.repo)
        self.assertFalse(result["invalidated"])
        self.assertEqual(result["affected_decisions"], [])
        records = self.trigger_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["head_sha"], self.fx.head())
        self.assertEqual(records[0]["detail"], {
            "affected_decisions": 0,
            "affected_tasks": 0,
            "claim_ref": "claim:k4-not-recorded",
        })

        # a second computation appends a second record (append-only, no raise)
        impact_of_invalidation("claim:k4-not-recorded", root=self.fx.repo)
        self.assertEqual(len(self.trigger_records()), 2)


if __name__ == "__main__":
    unittest.main()
