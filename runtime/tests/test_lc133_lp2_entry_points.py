"""LC1.33 LP2 — entry-point wiring for IMPLEMENTED_BUT_DORMANT capability rows.

Proves the two CLI dispatches added to ``tools/cosmos.py`` are real, reachable
entry points (not dormant code):

* ``cosmos continuity-demo`` — Cross-harness continuity + Cross-harness
  continuity demo rows (PV-C4); runs the flagship demo end to end.
* ``cosmos admit`` — Candidate learning admission gate row; runs the five-check
  plan-fidelity gate and fails closed when running code cannot be verified.

Also pins the exact module tokens the claims-matrix ``cli_dispatch`` surface
and strict-reachability analysis key on, so a future refactor cannot silently
re-dormant these rows.
"""

from __future__ import annotations

import io
import json
import re
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools.cosmos import build_parser, cmd_admit, cmd_continuity_demo, main

REPO_ROOT = Path(__file__).resolve().parents[2]

PACK = {
    "pack_version": "1.0",
    "environment_id": "lc133-lp2",
    "cases": {
        "LP2-1": {
            "case_id": "LP2-1",
            "task": {"scope_refs": ["node:lp2"], "anchor_refs": [],
                     "must_run_tests": []},
        }
    },
}

SUBMISSION = {
    "referenced_case_ids": ["LP2-1"],
    "touched_files": ["src/app.py"],
    "effects": [],
    "diff_summary": "lc1.33 lp2 wiring proof",
    "claimed_correction_ids": [],
}


def _write(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class TestContinuityDemoEntryPoint(unittest.TestCase):
    def test_subcommand_registered(self):
        args = build_parser().parse_args(["continuity-demo"])
        self.assertEqual(args.command, "continuity-demo")

    def test_cmd_runs_demo_to_pass_verdict(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_continuity_demo(None)
        out = buf.getvalue()
        self.assertEqual(rc, 0, out)
        self.assertIn("VERDICT: PASS", out)

    def test_main_dispatches_subcommand(self):
        buf = io.StringIO()
        with patch.object(sys, "argv", ["cosmos", "continuity-demo"]):
            with redirect_stdout(buf):
                rc = main()
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn("WORLD IDENTITY: unchanged", buf.getvalue())


class TestAdmissionGateEntryPoint(unittest.TestCase):
    def _fixtures(self, tmp: Path) -> tuple[Path, Path, Path]:
        pack = _write(tmp / "pack.json", PACK)
        submission = _write(tmp / "submission.json", SUBMISSION)
        workspace = tmp / "workspace"
        workspace.mkdir()
        return pack, submission, workspace

    def test_subcommand_registered(self):
        args = build_parser().parse_args([
            "admit", "--pack", "p.json", "--case", "LP2-1",
            "--submission", "s.json",
        ])
        self.assertEqual(args.command, "admit")

    def test_admits_when_running_code_verifies(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            pack, submission, workspace = self._fixtures(tmp)
            baseline = tmp / "baseline.json"  # absent: first run seeds it
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cmd_admit(
                    pack, "LP2-1", submission,
                    test_command="echo admission-gate-ok",
                    workspace=workspace,
                    baseline=baseline,
                    as_json=True,
                )
            payload = json.loads(buf.getvalue())
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertEqual(payload["verdict"], "pass")
            self.assertEqual(payload["summary"]["total"], 5)
            self.assertEqual(payload["summary"]["failed"], 0)

    def test_fails_closed_without_a_test_runner(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            pack, submission, _ = self._fixtures(tmp)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cmd_admit(pack, "LP2-1", submission, as_json=True)
            payload = json.loads(buf.getvalue())
            self.assertEqual(rc, 1)
            self.assertEqual(payload["verdict"], "fail")
            failed = {c["check"] for c in payload["per_check"] if not c["passed"]}
            self.assertEqual(failed, {"running_code"})

    def test_main_dispatches_subcommand(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            pack, submission, workspace = self._fixtures(tmp)
            baseline = tmp / "baseline.json"
            buf = io.StringIO()
            argv = [
                "cosmos", "admit",
                "--pack", str(pack),
                "--case", "LP2-1",
                "--submission", str(submission),
                "--test-command", "echo admission-gate-ok",
                "--workspace", str(workspace),
                "--baseline", str(baseline),
                "--json",
            ]
            with patch.object(sys, "argv", argv):
                with redirect_stdout(buf):
                    rc = main()
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertEqual(json.loads(buf.getvalue())["verdict"], "pass")

    def test_rejects_pack_without_cases(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            bad_pack = _write(tmp / "bad.json", {"environment_id": "x"})
            submission = _write(tmp / "s.json", SUBMISSION)
            err = io.StringIO()
            with redirect_stdout(err):  # keeps the real stdout stream untouched
                rc = cmd_admit(bad_pack, "LP2-1", submission)
            self.assertEqual(rc, 2)


class TestReachabilitySurfaceTokens(unittest.TestCase):
    """The claims-matrix cli_dispatch surface keys on bare module tokens in
    tools/cosmos.py; a dotted-only import would leave the rows UNPROVEN."""

    def test_cli_source_carries_bare_module_tokens(self):
        source = (REPO_ROOT / "tools" / "cosmos.py").read_text(encoding="utf-8")
        self.assertRegex(source, r"(?<![\w.])cosmos_continuity_demo(?![\w])")
        self.assertRegex(source, r"(?<![\w.])admission_gate(?![\w])")

    def test_cli_module_importable_as_entry(self):
        # Entry point must be executable the same way CI invokes it.
        proc = subprocess.run(
            [sys.executable, "-m", "tools.cosmos", "admit", "--help"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("usage: cosmos admit", proc.stdout)
        self.assertIn("admission pack", proc.stdout)


# --- LC1.33 H4: Harness compatibility profiles ------------------------------

# The three profile packages whose compatibility profiles are activated as
# doorways by the `cosmos harnesses` dispatch. (effect-bridge is not a
# doorway adapter; its activation is its own package suite, now a CI matrix
# leg in .github/workflows/cosmos-ts-packages.yml.)
PROFILE_PACKAGE_BY_ADAPTER = {
    "claude-code": ("integrations/harnesses/claude-code", "CLAUDE_DOOR"),
    "codex-cli": ("integrations/harnesses/codex", "CODEX_DOOR"),
    "opencode": ("integrations/harnesses/opencode", "OPENCODE_DOOR"),
}


class TestHarnessProfileActivationDispatch(unittest.TestCase):
    """H4: profile activation must flow through `cosmos harnesses`.

    Part 1 runs the real dispatch (`tools.cosmos.main` -> run_harnesses_cli
    -> harness_catalog_report -> attach_adapter) and requires every
    profile-backed adapter to actually activate (probe_passed) on this
    machine. Part 2 pins the activated doorway markers to the exact
    constants the TypeScript profile packages define, so the doorway the
    dispatch writes IS the profile contract — not a look-alike.
    """

    def _detect_report(self) -> dict:
        buf = io.StringIO()
        argv = ["cosmos", "harnesses", "detect", "--json"]
        with patch.object(sys, "argv", argv):
            with redirect_stdout(buf):
                rc = main()
        self.assertEqual(rc, 0, buf.getvalue())
        return json.loads(buf.getvalue())

    def test_dispatch_activates_every_profile_backed_adapter(self):
        report = self._detect_report()
        entries = report["adapters"]
        for adapter_name in PROFILE_PACKAGE_BY_ADAPTER:
            with self.subTest(adapter=adapter_name):
                entry = entries[adapter_name]
                self.assertTrue(
                    entry["probe_passed"],
                    f"{adapter_name} doorway activation failed: "
                    f"{entry.get('probe_error')}",
                )
                self.assertIn(entry["ring"], ("verified", "probed"))
                self.assertTrue(entry["target"])

    def test_activated_doorway_markers_equal_profile_constants(self):
        from tools.cosmos_project_adapters import get_adapter

        for adapter_name, (pkg_dir, door_const) in PROFILE_PACKAGE_BY_ADAPTER.items():
            with self.subTest(adapter=adapter_name):
                context_delivery = (
                    REPO_ROOT / pkg_dir / "src" / "context-delivery.ts"
                ).read_text(encoding="utf-8")
                adapter = get_adapter(adapter_name)
                for suffix, adapter_marker in (
                    ("START", adapter.start_marker),
                    ("END", adapter.end_marker),
                ):
                    match = re.search(
                        rf"export const {door_const}_{suffix} = '([^']+)'",
                        context_delivery,
                    )
                    self.assertIsNotNone(
                        match, f"{door_const}_{suffix} not found in {pkg_dir}")
                    self.assertEqual(
                        match.group(1), adapter_marker,
                        f"dispatch-activated doorway marker for {adapter_name} "
                        f"diverges from the {pkg_dir} profile contract",
                    )

    def test_effect_bridge_activation_is_a_ci_matrix_leg(self):
        # effect-bridge has no doorway adapter entry; its profile activation
        # proof is its package suite, wired into CI by this lane.
        workflow = (
            REPO_ROOT / ".github" / "workflows" / "cosmos-ts-packages.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("integrations/harnesses/effect-bridge", workflow)
        self.assertIn("integrations/harnesses/claude-code", workflow)
        self.assertIn("integrations/harnesses/codex", workflow)
        self.assertIn("integrations/harnesses/opencode", workflow)


if __name__ == "__main__":
    unittest.main()
