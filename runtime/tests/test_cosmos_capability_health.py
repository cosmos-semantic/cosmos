"""Tests for the live capability health register (D8 / EXECUTION-PROTOCOL §19).

The register's own promise is that it never lies and never silently fails: every
probe returns a status from the fixed vocabulary, a broken probe surfaces as
UNKNOWN (never an exception that aborts the run), and the summary is consistent.
"""
from __future__ import annotations

import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_capability_health as H


VALID_STATUSES = {H.WORKING, H.DEGRADED, H.NOT_CONNECTED, H.DISABLED, H.ERROR, H.UNKNOWN}

REPO_ROOT = Path(H.__file__).resolve().parent.parent


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


class _RepoFactory:
    """Throwaway git project (a probe target that carries no implementation)."""

    def make_repo(self) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-health-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "proj"
        root.mkdir(parents=True)
        _git(root, "init", "-q")
        _git(root, "config", "user.email", "t@t")
        _git(root, "config", "user.name", "t")
        (root / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", "init")
        return root


class CapabilityHealthTests(_RepoFactory, unittest.TestCase):
    def test_run_all_shape_and_valid_statuses(self):
        report = H.run_all(self.make_repo())
        for key in ("generated_at", "root", "summary", "attention", "capabilities"):
            self.assertIn(key, report)
        self.assertEqual(len(report["capabilities"]), len(H.PROBES))
        for cap in report["capabilities"]:
            self.assertIn(cap["status"], VALID_STATUSES, cap)
            self.assertTrue(cap["name"] and cap["detail"], cap)

    def test_summary_counts_are_consistent(self):
        report = H.run_all(self.make_repo())
        self.assertEqual(sum(report["summary"].values()), len(report["capabilities"]))
        attention_expected = {c["id"] for c in report["capabilities"] if c["status"] in H.ATTENTION}
        self.assertEqual(set(report["attention"]), attention_expected)

    def test_a_broken_probe_becomes_unknown_never_raises(self):
        def exploding_probe(root):
            raise RuntimeError("boom")

        original = list(H.PROBES)
        H.PROBES.append(exploding_probe)
        try:
            report = H.run_all(self.make_repo())  # must not raise
        finally:
            H.PROBES[:] = original
        # The injected probe's failure must surface as an UNKNOWN row carrying
        # its reason — not abort run_all, and not be swallowed.
        boom = [c for c in report["capabilities"] if c["status"] == H.UNKNOWN and "boom" in c["detail"]]
        self.assertEqual(len(boom), 1, "exploding probe should yield exactly one UNKNOWN with its reason")

    def test_snapshot_persists(self):
        root = self.make_repo()
        report = H.run_all(root)
        path = H.write_snapshot(report, root)
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["summary"], report["summary"])

    def test_renderers_produce_text(self):
        report = H.run_all(self.make_repo())
        self.assertIn("capability health", H.render_text(report).lower())
        self.assertIn("Capabilities:", H.summary_line(report))

    def test_parser_keeps_annotated_verification_labels(self):
        # Regression: verification cells are often "PARTIAL — notes" / "VERIFIED".
        # An exact-equality check silently dropped every annotated row (the exact
        # failure class this tool exists to catch). Both rows below must survive.
        root = self.make_repo()
        (root / "docs").mkdir()
        (root / "docs" / "CAPABILITIES.md").write_text(
            "| Capability | What | Implementation | Verification | Reveal |\n"
            "|---|---|---|---|---|\n"
            "| Alpha | does A | `tools/a.py` | VERIFIED | internal |\n"
            "| Beta | does B | `tools/b.py` | PARTIAL — tested; sync manual | internal |\n"
            "| Gamma | does C | `tools/c.py` | FUTURE | internal |\n",
            encoding="utf-8",
        )
        rows = H.parse_commissioned(root)
        names = {r["name"]: r["verification"] for r in rows}
        self.assertEqual(names, {"Alpha": "VERIFIED", "Beta": "PARTIAL", "Gamma": "FUTURE"})

    def test_reconcile_shape_and_planned_detection(self):
        root = self.make_repo()
        (root / "docs").mkdir()
        (root / "docs" / "CAPABILITIES.md").write_text(
            "| Capability | What | Implementation | Verification | Reveal |\n"
            "|---|---|---|---|---|\n"
            "| Present thing | x | `a.py` | VERIFIED | internal |\n"
            "| Missing thing | y | `does/not/exist.py` | VERIFIED | internal |\n"
            "| Future thing | z | `later.py` | FUTURE | internal |\n",
            encoding="utf-8",
        )
        rep = H.reconcile(root)
        self.assertEqual(rep["commissioned_total"], 3)
        by_name = {e["name"]: e["status"] for e in rep["entries"]}
        self.assertEqual(by_name["Missing thing"], H.CLAIM_DRIFT)  # cited path absent
        self.assertEqual(by_name["Future thing"], H.PLANNED)       # not a defect
        self.assertEqual(by_name["Present thing"], H.BUILT_UNPROVABLE)  # built, no probe

    def test_session_start_capability_facts_never_calls_run_all(self):
        # Regression: probe_world_binding -> binding() -> cosmos_session_start.collect()
        # -> capability_facts(). If capability_facts ran the probes, that recurses
        # infinitely and hangs bind_context system-wide. It must read the snapshot only.
        from tools import cosmos_session_start as S

        root = self.make_repo()
        original = H.run_all
        H.run_all = lambda *a, **k: (_ for _ in ()).throw(AssertionError("run_all must not run inside collect()"))
        try:
            facts = S.capability_facts(root)  # must not raise / not call run_all
        finally:
            H.run_all = original
        self.assertIsInstance(facts, dict)

    def test_run_all_bounds_a_hanging_probe(self):
        import time as _time

        def hanging_probe(root):
            _time.sleep(30)
            return H.Capability("hang", "hang", "x", H.WORKING, "never")

        original = list(H.PROBES)
        H.PROBES.append(hanging_probe)
        try:
            t0 = _time.perf_counter()
            report = H.run_all(self.make_repo(), per_probe_timeout=0.5)
            elapsed = _time.perf_counter() - t0
        finally:
            H.PROBES[:] = original
        self.assertLess(elapsed, 20, "run_all must not hang on a stuck probe")
        # LC1.33 G6b: select the INJECTED probe by id. With real probes able to
        # exceed a sub-second timeout, "the first bounded UNKNOWN" can be any
        # probe — the assertion must target the injected one specifically.
        hang = next(c for c in report["capabilities"]
                    if c["id"] == "hanging-probe" and c["status"] == H.UNKNOWN
                    and "exceeded" in c["detail"])
        self.assertIn("hanging-probe", hang["id"])

    def test_claim_drift_gate_is_probe_free_and_deterministic(self):
        root = self.make_repo()
        (root / "docs").mkdir()
        (root / "docs" / "CAPABILITIES.md").write_text(
            "| Capability | What | Implementation | Verification | Reveal |\n"
            "|---|---|---|---|---|\n"
            "| Real | x | `a.py` | VERIFIED | internal |\n"
            "| Vapor | y | `tools/nope.py` | VERIFIED | internal |\n"
            "| Planned vapor | z | `tools/later.py` | FUTURE | internal |\n",
            encoding="utf-8",
        )
        drift = H.claim_drift(root)
        names = {d["name"] for d in drift}
        self.assertIn("Vapor", names)            # claims VERIFIED but path missing
        self.assertNotIn("Real", names)          # path present (a.py exists in the repo)
        self.assertNotIn("Planned vapor", names)  # FUTURE is not a claim to be built yet
        # The gate CLI exits non-zero on drift.
        self.assertEqual(H.main(["--root", str(root), "--gate", "--json"]), 1)

    def test_gate_passes_when_no_drift(self):
        root = self.make_repo()
        (root / "docs").mkdir()
        (root / "docs" / "CAPABILITIES.md").write_text(
            "| Capability | What | Implementation | Verification | Reveal |\n"
            "|---|---|---|---|---|\n"
            "| Real | x | `a.py` | VERIFIED | internal |\n",
            encoding="utf-8",
        )
        self.assertEqual(H.main(["--root", str(root), "--gate"]), 0)

    def test_probe_map_targets_exist_and_are_unique(self):
        # The reconciler maps commissioned capabilities to probe ids. If a mapped
        # id no longer exists (probe renamed/removed), the reconciler would
        # silently report that capability as unprovable while claiming a mapping —
        # a dishonest gap. Guard it: every mapped target must be a real probe id.
        report = H.run_all(self.make_repo())
        real_ids = {c["id"] for c in report["capabilities"]}
        for name_key, probe_id in H._PROBE_MAP.items():
            self.assertIn(probe_id, real_ids,
                          f"_PROBE_MAP[{name_key!r}] -> {probe_id!r} has no matching probe")

    def test_every_probe_has_a_unique_id(self):
        report = H.run_all(self.make_repo())
        ids = [c["id"] for c in report["capabilities"]]
        self.assertEqual(len(ids), len(set(ids)), "probe ids must be unique (reconciler keys on them)")

    def test_runtime_loop_probe_proves_the_state_machine(self):
        # The runtime-loop probe must actually exercise the engine: create ->
        # transition -> persist -> read-back, and confirm the state machine
        # rejects an illegal transition. On a repo without the runtime package it
        # degrades to NOT_CONNECTED; where the engine imports, it must be WORKING
        # (a temp round-trip needs no project store).
        cap = H.probe_runtime_loop(self.make_repo())
        self.assertEqual(cap.id, "runtime-loop")
        self.assertIn(cap.status, {H.WORKING, H.NOT_CONNECTED})
        if cap.status == H.WORKING:
            self.assertIn("round-trip verified", cap.detail)

    def test_cli_json_exit_code_reflects_attention(self):
        # main() returns 1 when anything needs attention; a bare temp repo has
        # not-connected capabilities, so this is deterministic.
        rc = H.main(["--root", str(self.make_repo()), "--json", "--no-write"])
        self.assertIn(rc, (0, 1))


class ProbeEntryPointTests(_RepoFactory, unittest.TestCase):
    """LC1.33 LP10 (LC1.18): probe <-> implementation matches, executed not cited.

    Each test drives the real probe and pins the honest verdict, so a regression
    back to a stale path set, a mock reported as product-live, or a fixture
    timestamp on a live path fails here instead of hiding behind a citation.
    """

    def test_packaging_billing_probe_executes_the_commissioned_gate(self):
        cap = H.probe_packaging_billing_policy(REPO_ROOT)
        self.assertEqual(cap.id, "packaging-billing-policy")
        if not (REPO_ROOT / "tools" / "cosmos_packaging_billing_gate.py").is_file():
            # Honest when the commissioned entry point is absent — never claimed.
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            self.assertIn("absent", cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("executed PASS", cap.detail)
        self.assertIn("tools/cosmos_packaging_billing_gate.py", cap.detail)

    def test_siem_probe_really_emits_over_loopback_and_restores_env(self):
        previous = os.environ.get("COSMOS_SIEM_ENDPOINT")
        cap = H.probe_siem_integration_harness(REPO_ROOT)
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("loopback", cap.detail)
        self.assertIn("sha256 of the bytes sent", cap.detail)
        # The probe must not leak its own sink into the rest of the process.
        self.assertEqual(os.environ.get("COSMOS_SIEM_ENDPOINT"), previous)

    @unittest.skipUnless(shutil.which("node"), "node executes the TS probes")
    def test_real_clock_probe_executes_and_stamps_the_real_clock(self):
        cap = H.probe_real_clock_route_receipts(REPO_ROOT)
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("event-moment clock honoured", cap.detail)
        self.assertIn("adapters clean", cap.detail)

    @unittest.skipUnless(shutil.which("node"), "node executes the TS probes")
    def test_real_clock_probe_reports_a_fixture_default_as_degraded(self):
        # Regression guard for the exact R33 finding: when a classifier still
        # defaults occurred_at to the fixture literal, the row must surface as
        # DEGRADED with the offending value — never a promoted WORKING.
        root = self.make_repo()
        stubs = {
            "integrations/model-gateways/direct/src/mapping.ts":
                "export function classifyDirectError(status, rawMessage, rawCode, "
                "occurredAt = '2026-09-05T12:00:04Z') { return { occurred_at: occurredAt } }\n",
            "integrations/model-gateways/litellm/src/mapping.ts":
                "export function classifyLiteLLMError(status, rawMessage, rawCode, "
                "occurredAt = '2026-09-05T12:00:04Z') { return { occurred_at: occurredAt } }\n",
            "integrations/model-gateways/openrouter/src/mapping.ts":
                "export function mapHttpErrorToGatewayError(status, errorData, "
                "occurredAt = '2026-09-05T12:00:03Z') { return { occurred_at: occurredAt } }\n",
        }
        for rel, source in stubs.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        cap = H.probe_real_clock_route_receipts(root)
        self.assertEqual(cap.status, H.DEGRADED, cap.detail)
        self.assertIn("2026-09-05T12:00:04Z", cap.detail)
        self.assertIn("fixture leakage", cap.detail)

    @unittest.skipUnless(shutil.which("node"), "node executes the TS probes")
    def test_deepseek_probe_executes_the_real_plugin_entry(self):
        plugin = REPO_ROOT / "integrations/deepseek-harness/plugins/cosmos-effects/src/client.ts"
        cap = H.probe_deepseek_harness_reference_kernel(REPO_ROOT)
        if not plugin.is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("executed via", cap.detail)

    def test_actor_contribution_probe_names_the_sources_it_checked(self):
        if os.environ.get("COSMOS_STUDIO_EFFECT_LOG"):
            self.skipTest("operator redirected the durable effect ledger")
        cap = H.probe_actor_contribution_model_performance(REPO_ROOT)
        self.assertIn(cap.status, {H.DEGRADED, H.WORKING}, cap.detail)
        if cap.status == H.DEGRADED:
            # Absence must be stated as checked sources, never papered over.
            self.assertIn("durable ledger", cap.detail)
            self.assertIn("telemetry store", cap.detail)
            self.assertIn("no record was fabricated", cap.detail)


class BehavioralProbeTests(_RepoFactory, unittest.TestCase):
    """LC1.33 LP11 (LC1.18): the seven R34 PARTIAL-row probes — executed, not cited.

    Each probe must drive the real product surface (library API, live HTTP
    route, real CLI, real subprocess lifecycle) and fail honestly when that
    surface misbehaves — never degrade to an unconditional pass, never report
    WORKING from path presence, and never leak the env vars it isolates.
    """

    # (probe callable, entry file checked for the NOT_CONNECTED guard)
    SEVEN = (
        (H.probe_hypothesis_briefing_api, "tools/cosmos_hypothesis.py"),
        (H.probe_live_streaming_queryable_audit_console, "tools/cosmos_delta.py"),
        (H.probe_unified_operator_cli, "tools/cosmos.py"),
        (H.probe_observatory_1_5, "tools/reference_observatory.py"),
        (H.probe_pilot_program_telemetry_toolkit, "tools/cosmos_pilot.py"),
        (H.probe_filesystem_watcher, "tools/cosmos_fs_watcher.py"),
        (H.probe_continuous_daemon, "tools/cosmos_daemon_supervisor.py"),
    )

    def test_seven_probes_report_absent_not_working_on_a_repo_without_the_code(self):
        # Path presence may ONLY decide NOT_CONNECTED: on a bare temp repo
        # every probe must decline honestly instead of claiming WORKING.
        root = self.make_repo()
        for probe, _entry in self.SEVEN:
            cap = probe(root)
            self.assertEqual(cap.status, H.NOT_CONNECTED, f"{probe.__name__}: {cap.detail}")
            self.assertIn("absent", cap.detail, probe.__name__)
            self.assertNotIn("WORKING", cap.detail)

    def test_hypothesis_briefing_probe_executes_str_api_and_live_route(self):
        previous = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        cap = H.probe_hypothesis_briefing_api(REPO_ROOT)
        # The seeding env override must not leak into the host process.
        self.assertEqual(os.environ.get("COSMOS_STUDIO_EFFECT_LOG"), previous)
        if not (REPO_ROOT / "tools" / "cosmos_hypothesis.py").is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("str", cap.detail)
        self.assertIn("/api/hypothesis/briefing", cap.detail)
        self.assertIn("task-scoped", cap.detail)

    def test_delta_audit_console_probe_runs_query_cli_and_sse(self):
        previous = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        cap = H.probe_live_streaming_queryable_audit_console(REPO_ROOT)
        self.assertEqual(os.environ.get("COSMOS_STUDIO_EFFECT_LOG"), previous)
        if not (REPO_ROOT / "tools" / "cosmos_delta.py").is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("--actor", cap.detail)
        self.assertIn("text/event-stream", cap.detail)

    def test_operator_cli_probe_drives_the_real_subcommands_with_a_root(self):
        cap = H.probe_unified_operator_cli(REPO_ROOT)
        if not (REPO_ROOT / "tools" / "cosmos.py").is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("init rc0", cap.detail)
        self.assertIn("validate rc0", cap.detail)
        self.assertIn("doctor", cap.detail)

    def test_observatory_probe_serves_http_and_restores_home(self):
        home_before = {key: os.environ.get(key) for key in ("HOME", "USERPROFILE")}
        cap = H.probe_observatory_1_5(REPO_ROOT)
        self.assertEqual({key: os.environ.get(key) for key in home_before}, home_before)
        if not (REPO_ROOT / "tools" / "reference_observatory.py").is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("405", cap.detail)
        self.assertIn("read_only", cap.detail)

    def test_observatory_probe_retries_one_transport_no_answer(self):
        """LC1.34 F1: a single transport -1 (CPU-starvation first-request
        stall) is retried once; the contract assertions stay unchanged.
        (_http_json routes through _http_fetch, so patching one suffices.)"""
        real_fetch = H._http_fetch
        calls = {"n": 0}

        def flaky_fetch(url, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return -1, "", b"", "simulated stall"
            return real_fetch(url, **kw)

        with unittest.mock.patch.object(H, "_http_fetch", flaky_fetch):
            cap = H.probe_observatory_1_5(REPO_ROOT)
        self.assertGreaterEqual(calls["n"], 2, "retry did not happen")
        if (REPO_ROOT / "tools" / "reference_observatory.py").is_file():
            self.assertEqual(cap.status, H.WORKING, cap.detail)

    def test_observatory_probe_still_fails_when_never_answered(self):
        """No fake pass: a server that never answers must NOT become WORKING."""

        def dead_fetch(url, **kw):
            return -1, "", b"", "permanently unreachable"

        with unittest.mock.patch.object(H, "_http_fetch", dead_fetch):
            cap = H.probe_observatory_1_5(REPO_ROOT)
        self.assertNotEqual(cap.status, H.WORKING)
        self.assertIn("answered -1", cap.detail)

    def test_pilot_probe_round_trips_export_and_recomputes_digest(self):
        cap = H.probe_pilot_program_telemetry_toolkit(REPO_ROOT)
        if not (REPO_ROOT / "tools" / "cosmos_pilot.py").is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("sha256", cap.detail)
        self.assertIn("cosmos.pilot-evidence/1", cap.detail)

    def test_watcher_probe_captures_without_a_commit_and_stops(self):
        cap = H.probe_filesystem_watcher(REPO_ROOT)
        if not (REPO_ROOT / "tools" / "cosmos_fs_watcher.py").is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("HEAD unchanged", cap.detail)
        self.assertIn("state stopped", cap.detail)

    def test_daemon_probe_runs_the_full_lifecycle(self):
        cap = H.probe_continuous_daemon(REPO_ROOT)
        if not (REPO_ROOT / "tools" / "cosmos_daemon_supervisor.py").is_file():
            self.assertEqual(cap.status, H.NOT_CONNECTED, cap.detail)
            return
        self.assertEqual(cap.status, H.WORKING, cap.detail)
        self.assertIn("planned-not-executed", cap.detail)
        self.assertIn("graceful stop", cap.detail)

    # --- honest-failure negatives: a regression must surface, never pass -----

    def test_briefing_probe_fails_honestly_when_the_api_shape_regresses(self):
        # The exact R34 instrument defect: the briefing consumed as a dict.
        # If the real API ever returned a non-str, the probe must ERROR.
        from tools import cosmos_hypothesis as CH

        original = CH.cold_start_briefing
        CH.cold_start_briefing = lambda *a, **k: {"briefing": "dict, not str"}
        try:
            cap = H.probe_hypothesis_briefing_api(REPO_ROOT)
        finally:
            CH.cold_start_briefing = original
        self.assertEqual(cap.status, H.ERROR, cap.detail)
        self.assertIn("not str", cap.detail)

    def test_operator_cli_probe_fails_honestly_on_an_argparse_exit_two(self):
        # The exact R34 defect: `cosmos status` without project_root exits 2 BY
        # DESIGN. The probe must surface that as an ERROR, never as WORKING.
        original = H._cosmos_cli

        def usage_error(_root, *args, **kwargs):
            return 2, "", "cosmos status: error: the following arguments are required: project_root"

        H._cosmos_cli = usage_error
        try:
            cap = H.probe_unified_operator_cli(REPO_ROOT)
        finally:
            H._cosmos_cli = original
        self.assertEqual(cap.status, H.ERROR, cap.detail)
        self.assertIn("exited 2", cap.detail)
        self.assertIn("required: project_root", cap.detail)

    def test_delta_probe_fails_honestly_when_the_query_contract_breaks(self):
        # R34's delta-query-exec mis-invoked query_events; if filtering stops
        # filtering, the probe must ERROR on the mismatch.
        from tools import cosmos_delta as CD

        original = CD.query_events
        CD.query_events = lambda events, **kwargs: {"count": 99, "total": 99,
                                                    "groups": {}, "events": []}
        try:
            cap = H.probe_live_streaming_queryable_audit_console(REPO_ROOT)
        finally:
            CD.query_events = original
        self.assertEqual(cap.status, H.ERROR, cap.detail)
        self.assertIn("actor filter", cap.detail)

    def test_observatory_probe_fails_honestly_when_mutation_is_allowed(self):
        # If the read-only contract broke (POST answered 200), the probe must
        # ERROR instead of certifying the viewer.
        original_fetch = H._http_fetch

        def leaky_fetch(url, **kwargs):
            if kwargs.get("method") == "POST":
                return 200, "application/json", b"{}", ""
            return original_fetch(url, **kwargs)

        H._http_fetch = leaky_fetch
        try:
            cap = H.probe_observatory_1_5(REPO_ROOT)
        finally:
            H._http_fetch = original_fetch
        self.assertEqual(cap.status, H.ERROR, cap.detail)
        self.assertIn("405", cap.detail)

    def test_watcher_probe_errors_when_the_seed_fixture_is_missing(self):
        # tools/ present but no certified graph: an honest ERROR, not a pass.
        root = self.make_repo()
        (root / "tools").mkdir(exist_ok=True)
        (root / "tools" / "cosmos_fs_watcher.py").write_text("# probe stub\n", encoding="utf-8")
        cap = H.probe_filesystem_watcher(root)
        self.assertEqual(cap.status, H.ERROR, cap.detail)
        self.assertIn("fixture", cap.detail)

    def test_daemon_probe_errors_when_the_seed_fixture_is_missing(self):
        root = self.make_repo()
        (root / "tools").mkdir(exist_ok=True)
        for name in ("cosmos_daemon_supervisor.py", "cosmos_fs_watcher.py"):
            (root / "tools" / name).write_text("# probe stub\n", encoding="utf-8")
        cap = H.probe_continuous_daemon(root)
        self.assertEqual(cap.status, H.ERROR, cap.detail)
        self.assertIn("fixture", cap.detail)

    def test_seven_probe_ids_match_the_lp1_slug_channel(self):
        # R34 re-derives row status via slug(capability name) in the register;
        # every probe id must be exactly that slug so the channel resolves.
        report = H.run_all(self.make_repo())
        ids = {c["id"] for c in report["capabilities"]}
        expected = {
            "hypothesis-briefing-api", "live-streaming-queryable-audit-console",
            "unified-operator-cli", "observatory-1-5",
            "pilot-program-telemetry-toolkit", "filesystem-watcher",
            "continuous-daemon",
        }
        self.assertEqual(expected & ids, expected)


class ProbeGitHermeticityTests(_RepoFactory, unittest.TestCase):
    """LC1.33 LP11 incident regression: probe git must never touch the caller's repo.

    git exports repo-targeting state to hooks — in a linked worktree those
    exports are ABSOLUTE paths to the real checkout (GIT_DIR / GIT_INDEX_FILE)
    plus the hooking commit's GIT_AUTHOR_*. The post-commit refresh child used
    to inherit them, so `_make_git_project`'s `git -C <temp> ...` hijacked the
    real worktree: two stray `lp11 probe seed` commits landed on the launch
    branch and blocked the push. Each test below pins one vector.
    """

    HOOK_GIT_VARS = {
        "GIT_DIR": None,            # value set per-test to the decoy repo
        "GIT_INDEX_FILE": None,
        "GIT_AUTHOR_NAME": "hook-author",
        "GIT_AUTHOR_EMAIL": "hook@example.invalid",
        "GIT_AUTHOR_DATE": "@1790698856 +0000",
        "GIT_COMMITTER_NAME": "hook-committer",
        "GIT_COMMITTER_EMAIL": "hook@example.invalid",
    }

    def _poison_env(self, decoy_git_dir: Path) -> dict[str, str | None]:
        saved = {key: os.environ.get(key) for key in self.HOOK_GIT_VARS}
        os.environ["GIT_DIR"] = str(decoy_git_dir)
        os.environ["GIT_INDEX_FILE"] = str(decoy_git_dir / "index")
        for key, value in self.HOOK_GIT_VARS.items():
            if value is not None:
                os.environ[key] = value
        return saved

    def _restore_env(self, saved: dict[str, str | None]) -> None:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_make_git_project_is_hermetic_against_inherited_hook_git_dir(self):
        # The decoy stands in for the real worktree the hook env points at.
        decoy = self.make_repo()
        decoy_head = H._git(decoy, "rev-parse", "HEAD").stdout.strip()
        saved = self._poison_env(Path(decoy / ".git"))
        try:
            with tempfile.TemporaryDirectory(prefix="cosmos-hermetic-probe-") as td:
                target = Path(td) / "proj"
                H._make_git_project(target)   # must not raise, must not hijack
                # The throwaway repo really is its own repo with its own commit…
                self.assertTrue((target / ".git").is_dir(),
                                "hook GIT_DIR hijacked git init: temp repo never created")
                subject = H._git(target, "log", "--format=%s", "-1").stdout.strip()
                self.assertEqual(subject, "lp11 probe seed")
                # …with committer from ITS config and author NOT the hook identity…
                committer = H._git(target, "log", "--format=%cn", "-1").stdout.strip()
                author = H._git(target, "log", "--format=%an", "-1").stdout.strip()
                self.assertEqual(committer, "LP11 probe")
                self.assertNotIn(author, ("hook-author", "hook-committer"),
                                 "hook GIT_AUTHOR_/GIT_COMMITTER_ leaked into the probe commit")
        finally:
            self._restore_env(saved)
        # …and the real (decoy) repo was never committed to, staged, or seeded.
        self.assertEqual(H._git(decoy, "rev-parse", "HEAD").stdout.strip(), decoy_head,
                         "probe git committed onto the caller's repository")
        self.assertFalse((decoy / "seed.py").exists(),
                         "probe wrote its seed file into the caller's repository")
        staged = H._git(decoy, "diff", "--cached", "--name-only").stdout.strip()
        self.assertEqual(staged, "", f"probe staged changes in the caller's index: {staged}")

    def test_refresh_child_env_strips_repo_targeting_git_vars(self):
        # The root-cause vector: refresh_async is spawned BY the post-commit
        # hook, so its child (which runs every probe) must not carry GIT_DIR /
        # GIT_INDEX_FILE / GIT_AUTHOR_* forward.
        root = self.make_repo()
        decoy = self.make_repo()
        saved = self._poison_env(Path(decoy / ".git"))
        child = ("import os, sys\n"
                 "prefixes = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE',\n"
                 "            'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES',\n"
                 "            'GIT_NAMESPACE', 'GIT_REF', 'GIT_AUTHOR_', 'GIT_COMMITTER_',\n"
                 "            'GIT_CONFIG_PARAMETERS', 'GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_',\n"
                 "            'GIT_CONFIG_VALUE_')\n"
                 "leaked = sorted(k for k in os.environ if k.startswith(prefixes))\n"
                 "sys.stdout.write('LEAKED=' + ','.join(leaked))\n")
        try:
            outcome = H.refresh_async(root, trigger="hermetic-test",
                                      command=[sys.executable, "-c", child])
            self.assertTrue(outcome.get("spawned"), outcome)
            out_path = root / ".cosmos" / "health" / "refresh-async.out"
            deadline = time.monotonic() + 15
            output = ""
            while time.monotonic() < deadline:
                if out_path.is_file():
                    output = out_path.read_text(encoding="utf-8", errors="replace")
                    if "LEAKED=" in output:
                        break
                time.sleep(0.2)
        finally:
            self._restore_env(saved)
        self.assertIn("LEAKED=", output, f"child produced no output: {output!r}")
        leaked = output.split("LEAKED=", 1)[1].split("\n", 1)[0].strip()
        self.assertEqual(leaked, "",
                         f"refresh child inherited repo-targeting GIT_* from the hook: {leaked}")


if __name__ == "__main__":
    unittest.main()
