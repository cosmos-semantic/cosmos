"""LC1.18 assurance-spine tests — worker C2 (CAS + obligation automation + check-runner wiring).

Proves the three live claims this work unit activates, with trigger proof and
without ever self-certifying:

* **L6 (gap auto-filing)** — every persisted refresh files a durable per-capability
  gap record (``.cosmos/health/gaps.json``) with an OPEN/RESOLVED lifecycle; the
  snapshot carries the gap summary the SessionStart binding surfaces.
* **L5 (refresh on lifecycle events)** — ``refresh_async`` spawns a detached,
  bounded, non-fatal probe refresh with a durable trigger record; the
  post-commit hook is wired to call it (and to run EFF-1 advancement) before the
  per-machine manifest guard, still non-fatal, still exit 0.
* **L7 (CI liveness gate)** — ``liveness_gate`` fails a CI run when a gated
  capability is not live-probeable or has regressed vs the clean-checkout
  baseline, never writes the local register, and both workflow files are wired:
  ``cosmos-enforce.yml`` keeps the probe-free claim gate AND runs live probes;
  ``cosmos-assurance.yml`` runs the isolated check runner with visible progress.
* **EFF-1 single certification path** — eligible-completion advancement calls
  only ``obligations.auto_certify`` (→ ``certify``), records CERTIFICATION
  DENIED refusals instead of routing around them, and never writes the ledger.

Focused suite: ``python -m unittest runtime.tests.test_cosmos_capability_health
runtime.tests.test_assurance_spine_c2 -v``.
"""
from __future__ import annotations

import json
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools import cosmos_capability_health as H  # noqa: E402
from tools import cosmos_obligations as O  # noqa: E402


def _cap(cid: str, status: str, name: str | None = None) -> H.Capability:
    return H.Capability(cid, name or cid, "Test", status, f"detail for {cid}", f"fix {cid}")


def _reap_out_file(root: Path, timeout: float = 15.0) -> None:
    """Wait for the detached child to release refresh-async.out.

    The child inherits the stdio handle from ``refresh_async`` and holds it
    until it exits; TemporaryDirectory cleanup on Windows fails with a sharing
    violation if it races the child. Retrying-unlink is the portable probe: a
    successful delete proves every handle is closed.
    """
    out = root / ".cosmos" / "health" / "refresh-async.out"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            out.unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(0.2)


def _report(caps: list[H.Capability], head: str = "0123456789ab", at: str = "2026-09-27T00:00:00Z") -> dict:
    summary = {s: sum(1 for c in caps if c.status == s)
               for s in (H.WORKING, H.DEGRADED, H.NOT_CONNECTED, H.DISABLED, H.ERROR, H.UNKNOWN)}
    return {
        "generated_at": at, "root": ".", "head": head, "summary": summary,
        "attention": [c.id for c in caps if c.attention()],
        "capabilities": [asdict(c) for c in caps],
    }


class GapFilingTests(unittest.TestCase):
    """L6: the CAS auto-files durable gap records on every refresh."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-gap-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_refresh_files_gap_register_and_snapshot_carries_it(self) -> None:
        report = _report([_cap("guard", H.NOT_CONNECTED), _cap("semantic-embeddings", H.DEGRADED),
                          _cap("continuation", H.WORKING), _cap("nexus-gateway", H.DISABLED)])
        H.write_snapshot(report, self.root)
        reg = json.loads((self.root / H.GAP_REGISTER_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(reg["schema"], H.GAP_SCHEMA)
        # Degraded and not-connected are gaps; working and policy-disabled are not.
        self.assertEqual(reg["open"], ["guard", "semantic-embeddings"])
        by_id = {g["id"]: g for g in reg["gaps"]}
        self.assertEqual(by_id["guard"]["state"], "OPEN")
        self.assertIn("fix guard", by_id["guard"]["remediation"])
        snap = json.loads((self.root / H.SNAPSHOT_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(snap["gaps"]["open"], ["guard", "semantic-embeddings"])
        self.assertEqual(snap["gaps"]["path"], H.GAP_REGISTER_RELATIVE.as_posix())

    def test_gap_lifecycle_opens_once_then_counts_occurrences_and_resolves(self) -> None:
        H.write_snapshot(_report([_cap("retrieval-index", H.NOT_CONNECTED)], at="t1"), self.root)
        H.write_snapshot(_report([_cap("retrieval-index", H.NOT_CONNECTED)], at="t2"), self.root)
        reg = json.loads((self.root / H.GAP_REGISTER_RELATIVE).read_text(encoding="utf-8"))
        rec = reg["gaps"][0]
        self.assertEqual(rec["state"], "OPEN")
        self.assertEqual(rec["occurrences"], 2, "a persistent gap is counted, not re-opened")
        self.assertEqual(rec["first_seen"]["at"], "t1", "first_seen must not be overwritten")
        self.assertEqual(rec["last_seen"]["at"], "t2")
        # Recovery resolves the record durably; the history is kept, not deleted.
        H.write_snapshot(_report([_cap("retrieval-index", H.WORKING)], at="t3"), self.root)
        reg = json.loads((self.root / H.GAP_REGISTER_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(reg["open"], [])
        self.assertEqual(reg["gaps"][0]["state"], "RESOLVED")
        self.assertEqual(reg["gaps"][0]["resolved_at"]["at"], "t3")

    def test_unreadable_register_is_rebuilt_not_fatal(self) -> None:
        (self.root / H.GAP_REGISTER_RELATIVE).parent.mkdir(parents=True, exist_ok=True)
        (self.root / H.GAP_REGISTER_RELATIVE).write_text("{not json", encoding="utf-8")
        H.write_snapshot(_report([_cap("guard", H.NOT_CONNECTED)]), self.root)
        reg = json.loads((self.root / H.GAP_REGISTER_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(reg["open"], ["guard"])

    def test_render_surfaces_open_gaps(self) -> None:
        report = _report([_cap("guard", H.NOT_CONNECTED)])
        report["gaps"] = {"open": ["guard"], "path": ".cosmos/health/gaps.json"}
        text = H.render_text(report)
        self.assertIn("Gaps: 1 open", text)


class LivenessGateTests(unittest.TestCase):
    """L7: CI fails when a gated capability is not live-probeable or regressed."""

    @staticmethod
    def _gated(statuses: dict[str, str]) -> dict[str, object]:
        # Bind id/status via defaults: comprehension variables are one cell.
        return {cid: (lambda root, _c=cid, _s=status: _cap(_c, _s))
                for cid, status in statuses.items()}

    def test_baseline_match_passes(self) -> None:
        gated = self._gated({"a": H.WORKING, "b": H.DISABLED})
        with mock.patch.object(H, "LIVENESS_GATED", gated):
            rep = H.liveness_gate(Path(tempfile.gettempdir()), {"a": H.WORKING, "b": H.DISABLED})
        self.assertEqual(rep["verdict"], "PASS", rep["failures"])
        self.assertEqual(rep["failures"], [])

    def test_regression_fails(self) -> None:
        gated = self._gated({"a": H.NOT_CONNECTED, "b": H.DEGRADED})
        with mock.patch.object(H, "LIVENESS_GATED", gated):
            rep = H.liveness_gate(Path(tempfile.gettempdir()), {"a": H.WORKING, "b": H.WORKING})
        self.assertEqual(rep["verdict"], "FAIL")
        kinds = {f["id"]: f["kind"] for f in rep["failures"]}
        self.assertEqual(set(kinds), {"a", "b"})
        self.assertTrue(all(k == "live-regressed" for k in kinds.values()))
        # The regression report names the exact baseline -> observed transition.
        detail = next(f for f in rep["failures"] if f["id"] == "a")
        self.assertEqual((detail["baseline"], detail["status"]), (H.WORKING, H.NOT_CONNECTED))

    def test_probe_hang_or_crash_is_not_live_probeable(self) -> None:
        def broken(root):
            raise RuntimeError("probe exploded")

        with mock.patch.object(H, "LIVENESS_GATED", {"a": broken}):
            rep = H.liveness_gate(Path(tempfile.gettempdir()), {"a": H.WORKING})
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertEqual(rep["failures"][0]["kind"], "not-live-probeable")

    def test_removed_probe_fails_the_gate(self) -> None:
        with mock.patch.object(H, "LIVENESS_GATED", {}):
            rep = H.liveness_gate(Path(tempfile.gettempdir()), {"ghost": H.WORKING})
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("no longer exists", rep["failures"][0]["detail"])

    def test_improvement_passes_and_is_reported(self) -> None:
        gated = self._gated({"a": H.WORKING, "b": H.DISABLED})
        with mock.patch.object(H, "LIVENESS_GATED", gated):
            rep = H.liveness_gate(Path(tempfile.gettempdir()), {"a": H.NOT_CONNECTED, "b": H.NOT_CONNECTED})
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual({n["id"] for n in rep["notices"]}, {"a", "b"})

    def test_gate_is_probe_bounded_and_never_writes_the_register(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="cosmos-live-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with mock.patch.object(H, "LIVENESS_GATED", self._gated({"a": H.WORKING})):
            with mock.patch.object(H, "_run_probe_bounded", side_effect=lambda fn, root, t: fn(root)) as bounded:
                rep = H.liveness_gate(tmp, {"a": H.WORKING}, per_probe_timeout=3)
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(bounded.call_args.args[2], 3, "per-probe bound must be forwarded")
        self.assertFalse((tmp / H.SNAPSHOT_RELATIVE).exists(), "a CI probe run must not write the snapshot")
        self.assertFalse((tmp / H.GAP_REGISTER_RELATIVE).exists(), "a CI probe run must not write gaps")

    def test_cli_liveness_exit_codes(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="cosmos-live-cli-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        baseline = tmp / "baseline.json"
        baseline.write_text(json.dumps({"a": H.WORKING}), encoding="utf-8")
        with mock.patch.object(H, "LIVENESS_GATED", self._gated({"a": H.NOT_CONNECTED})):
            self.assertEqual(H.main(["--root", str(tmp), "--liveness", "--baseline", str(baseline)]), 1)
        with mock.patch.object(H, "LIVENESS_GATED", self._gated({"a": H.WORKING})):
            self.assertEqual(H.main(["--root", str(tmp), "--liveness", "--baseline", str(baseline)]), 0)
        # Claim gate and liveness gate compose without one disabling the other.
        with mock.patch.object(H, "LIVENESS_GATED", self._gated({"a": H.WORKING})):
            self.assertEqual(H.main(["--root", str(tmp), "--gate", "--liveness",
                                     "--baseline", str(baseline), "--json"]), 0)

    def test_embedded_baseline_is_coherent(self) -> None:
        self.assertEqual(set(H.LIVENESS_BASELINE), set(H.LIVENESS_GATED),
                         "every gated probe needs a baseline status (and vice versa)")
        for cid, status in H.LIVENESS_BASELINE.items():
            self.assertIn(status, H.STATUS_RANK, cid)
        # Gated ids are real probe ids (the reconciler's discipline, restated).
        self.assertTrue(all(isinstance(cid, str) and cid for cid in H.LIVENESS_GATED))
        # The baseline was recorded from a clean clone: it must not secretly
        # encode environment-dependent probes (git config, $HOME, gitignored
        # state) — those are exactly the ones excluded from gating.
        for env_dependent in ("git-hooks", "world-binding", "retrieval-index",
                              "semantic-embeddings", "harness-adapters"):
            self.assertNotIn(env_dependent, H.LIVENESS_BASELINE,
                             f"{env_dependent} fails on CI-local state, not on regressions")


class RefreshTriggerTests(unittest.TestCase):
    """L5: the refresh is triggered by real lifecycle events, detached + bounded."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-refresh-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_refresh_async_spawns_detached_and_records_trigger_proof(self) -> None:
        t0 = time.monotonic()
        outcome = H.refresh_async(self.root, trigger="post-commit",
                                  command=[sys.executable, "-c", "pass"])
        elapsed = time.monotonic() - t0
        self.assertTrue(outcome["spawned"], outcome)
        self.assertLess(elapsed, 5, "refresh_async must return without waiting for probes")
        lines = (self.root / H.REFRESH_LOG_RELATIVE).read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[-1])
        self.assertEqual((entry["event"], entry["trigger"]), ("spawned", "post-commit"))
        self.assertEqual(entry["pid"], outcome["pid"])
        _reap_out_file(self.root)

    def test_spawn_failure_is_recorded_and_never_raised(self) -> None:
        outcome = H.refresh_async(self.root, trigger="post-commit",
                                  command=[str(self.root / "no-such-binary")])
        self.assertFalse(outcome["spawned"])
        entry = json.loads((self.root / H.REFRESH_LOG_RELATIVE).read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(entry["event"], "spawn-failed")
        self.assertIn("error", entry)

    def test_cli_refresh_async_is_always_zero_and_dispatches(self) -> None:
        with mock.patch.object(H, "refresh_async", return_value={"spawned": True, "pid": 4242}) as sp:
            rc = H.main(["--root", str(self.root), "--refresh-async", "--trigger", "post-commit"])
        self.assertEqual(rc, 0, "a refresh trigger must never fail its caller")
        self.assertEqual(sp.call_args.args[0], self.root)
        self.assertEqual(sp.call_args.kwargs["trigger"], "post-commit")

    def test_async_child_utf8_output_never_crashes_on_non_ascii(self) -> None:
        outcome = H.refresh_async(self.root, trigger="post-commit",
                                  command=[sys.executable, "-c", "print('tasks \u2194 obligations \u2713')"])
        self.assertTrue(outcome["spawned"], outcome)
        # The child writes to a file with cp1252 as the Windows default; the
        # spawned env must force UTF-8 so the child cannot die on probe details.
        # Poll for the content (the parent creates the file at spawn time), then
        # reap the child so temp-dir cleanup cannot race its stdio handle.
        out = self.root / ".cosmos" / "health" / "refresh-async.out"
        deadline = time.monotonic() + 20
        text = ""
        while time.monotonic() < deadline:
            if out.exists():
                text = out.read_text(encoding="utf-8", errors="replace")
                if "\u2194" in text:
                    break
            time.sleep(0.2)
        _reap_out_file(self.root)
        self.assertIn("\u2194", text, "non-ASCII child output must not crash the detached refresh")


class PostCommitWiringTests(unittest.TestCase):
    """The post-commit hook actually wires the refresh + EFF-1 advancement."""

    HOOK = _REPO_ROOT / ".githooks" / "post-commit"

    def test_hook_contains_both_triggers_nonfatal_and_exit_zero(self) -> None:
        text = self.HOOK.read_text(encoding="utf-8")
        self.assertIn('--refresh-async --trigger post-commit', text)
        self.assertIn('--advance-eligible --trigger post-commit', text)
        # Non-fatal contract: neither invocation may change the hook's exit.
        for line in text.splitlines():
            if "--refresh-async" in line or "--advance-eligible" in line:
                self.assertIn("|| true", line, f"invocation must be non-fatal: {line}")
        self.assertTrue(text.rstrip().endswith("exit 0"), "post-commit must always exit 0")
        # Repository-state triggers run BEFORE the per-machine manifest guard
        # (a clone without cosmos.environment.json must still refresh CAS).
        self.assertLess(text.index("--refresh-async"), text.index("COSMOS_MANIFEST\" ] || exit 0"),
                        "CAS refresh must not depend on the per-machine manifest")

    def test_hook_shell_syntax_valid(self) -> None:
        sh = shutil.which("sh")
        if sh is None:  # pragma: no cover - POSIX shells exist wherever git bash does
            self.skipTest("no sh available")
        proc = subprocess.run([sh, "-n", str(self.HOOK)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class CiWiringTests(unittest.TestCase):
    """Assurance/CI wiring: live probes in enforce, runner in assurance."""

    ENFORCE = _REPO_ROOT / ".github" / "workflows" / "cosmos-enforce.yml"
    ASSURANCE = _REPO_ROOT / ".github" / "workflows" / "cosmos-assurance.yml"

    def test_enforce_keeps_claim_gate_and_adds_live_probes(self) -> None:
        text = self.ENFORCE.read_text(encoding="utf-8")
        self.assertIn("health --gate", text, "the probe-free claim gate must remain")
        self.assertIn("--liveness", text, "CI must actually run the live probes")
        self.assertIn("cosmos_enforce.py push", text, "the required enforcement floor must remain")

    def test_assurance_wires_the_isolated_check_runner(self) -> None:
        text = self.ASSURANCE.read_text(encoding="utf-8")
        self.assertIn("tools/cosmos_check_runner.py run --target HEAD", text)
        # Flag surface: profile + gate + optional baseline flow through, so the
        # runner's surface can grow (S1 shards) without restructuring the wiring.
        self.assertIn("--profile", text)
        self.assertIn("--gate", text)
        self.assertIn("--baseline", text)
        # Ratchet without a baseline must fail closed, like the runner itself.
        self.assertIn("requires baseline_receipt", text)

    def test_assurance_avoids_opaque_long_runs(self) -> None:
        text = self.ASSURANCE.read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch", text, "full runs are dispatchable and visible")
        self.assertIn("schedule", text, "full runs run on a schedule, not per push")
        self.assertIn("timeout-minutes", text, "every job has a hard ceiling")
        self.assertIn("sleep 30", text, "progress heartbeat keeps long runs non-opaque")
        self.assertIn("GITHUB_STEP_SUMMARY", text, "receipt verdict surfaces in the job summary")
        # Quick tier on PRs: the fast profile keeps the per-PR signal cheap.
        self.assertIn("profile quick", text)
        # Read-only token: the workflow must never push or rewrite history.
        self.assertIn("contents: read", text)
        self.assertNotIn("contents: write", text)

    def test_assurance_does_not_redeclare_required_check_floor(self) -> None:
        # The floor lives in community-ci / cosmos-certification (coordinator-
        # owned). This workflow only adds coverage; it must not claim to be the
        # floor or mutate branch protection.
        text = self.ASSURANCE.read_text(encoding="utf-8")
        self.assertNotIn("gh pr checks", text)
        self.assertNotIn("branch-protection", text)


class Eff1SinglePathTests(unittest.TestCase):
    """EFF-1: eligible-completion advancement uses THE certification path only."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-advance-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.receipts = self.root / O.RECEIPTS_RELATIVE
        self.receipts.mkdir(parents=True)
        (self.receipts / f"chk-{'a' * 20}.json").write_text("{\"gate_verdict\": \"PASS\"}", encoding="utf-8")

    def test_advancement_calls_auto_certify_once_and_is_idempotent(self) -> None:
        with mock.patch.object(O, "auto_certify", return_value={"certified": ["OBL-X"], "skipped": []}) as ac:
            out = H.advance_eligible(self.root, trigger="post-commit")
            self.assertEqual(out["attempted"], 1)
            self.assertEqual(ac.call_count, 1)
            self.assertEqual(ac.call_args.args[0], self.root)
            self.assertIn(f"chk-{'a' * 20}", ac.call_args.args[1])
            again = H.advance_eligible(self.root, trigger="post-commit")
        self.assertEqual(again["attempted"], 0, "the watermark must not re-try a receipt")
        self.assertEqual(ac.call_count, 1)

    def test_denial_is_recorded_not_bypassed(self) -> None:
        denied = O.ObligationError("CERTIFICATION DENIED: no live attestation for this obligation")
        with mock.patch.object(O, "auto_certify", side_effect=denied):
            out = H.advance_eligible(self.root, trigger="post-commit")  # must not raise
        self.assertEqual(out["results"][0]["status"], "denied")
        self.assertIn("CERTIFICATION DENIED", out["results"][0]["reason"])
        log = (self.root / H.ADVANCE_LOG_RELATIVE).read_text(encoding="utf-8")
        self.assertIn("CERTIFICATION DENIED", log, "the refusal must be durable, not silent")

    def test_unexpected_error_is_durably_reported_never_raised(self) -> None:
        with mock.patch.object(O, "auto_certify", side_effect=RuntimeError("boom")):
            out = H.advance_eligible(self.root, trigger="post-commit")
        self.assertEqual(out["results"][0]["status"], "error")
        self.assertIn("boom", out["results"][0]["reason"])

    def test_no_receipts_logs_the_checked_trigger(self) -> None:
        for p in self.receipts.glob("chk-*.json"):
            p.unlink()
        out = H.advance_eligible(self.root, trigger="post-commit")
        self.assertEqual(out["attempted"], 0)
        entry = json.loads((self.root / H.ADVANCE_LOG_RELATIVE).read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(entry["status"], "checked")
        self.assertEqual(entry["trigger"], "post-commit")

    def test_health_module_never_touches_the_ledger(self) -> None:
        # Structural honesty guard: there is exactly one certification path, in
        # tools/cosmos_obligations.py. This module must not carry a second one.
        source = (_REPO_ROOT / "tools" / "cosmos_capability_health.py").read_text(encoding="utf-8")
        self.assertNotIn("_append_events", source)
        self.assertNotIn("ledger.jsonl", source)
        self.assertIn("auto_certify", source, "advancement must route through the single path")

    def test_cli_advance_eligible_is_always_zero(self) -> None:
        rc = H.main(["--root", str(self.root), "--advance-eligible", "--trigger", "post-commit", "--json"])
        self.assertEqual(rc, 0, "EFF-1 advancement must never fail its caller")


if __name__ == "__main__":
    unittest.main()
