"""Merge gate: the pure rules (trust paths, step selection, refusals, the verdict, the protection call, holdout
validation). The end-to-end behaviour is proven by scripts/demo/g_gate.ps1 on a throwaway repository."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import inspect
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

from runtime.tests.gate_local_support import LocalGate, TRUST_FILE, CLAIM, isolated_gate_env
from tools import cosmos_gate as gate
from tools import cosmos_gate_holdout as holdout
from tools import cosmos_gate_profile as profile_rules
from tools import cosmos_vault as vault


class _Forge:
    def __init__(self, owner="owner-user"):
        self._owner = owner

    def owner(self):
        return self._owner


PROFILE = {
    "required": [
        {"name": "compile", "always": True, "argv": ["true"]},
        {"name": "tests/test_pricing.py", "when_changed": ["src/pricing/"], "argv": ["true"]},
    ],
    "advisory": [
        {"name": "model:recall", "when_changed": ["src/"], "argv": ["true"]},
    ],
}


class TrustAndSafetyTests(unittest.TestCase):
    def test_gate_code_workflows_and_gate_config_are_trust_paths(self):
        self.assertTrue(gate.is_trust_path("tools/cosmos_gate.py"))
        self.assertTrue(gate.is_trust_path("tools/cosmos_gate_holdout.py"))
        self.assertTrue(gate.is_trust_path(".github/workflows/ci.yml"))
        self.assertTrue(gate.is_trust_path("gate/profile.json"))
        self.assertFalse(gate.is_trust_path("tools/cosmos_bind.py"))
        self.assertFalse(gate.is_trust_path("src/pricing/price.py"))

    def test_a_fork_pr_is_refused(self):
        pr = {"head_repo": "stranger/origin", "base_repo": "owner/origin", "author": "owner-user"}
        reasons = gate.safety_refusals(_Forge(), pr, ["src/pricing/price.py"])
        self.assertTrue(reasons and "fork" in reasons[0])

    def test_a_pr_not_opened_by_the_owner_is_refused(self):
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "someone-else"}
        reasons = gate.safety_refusals(_Forge(), pr, ["src/pricing/price.py"])
        self.assertTrue(any("not opened by the owner" in r for r in reasons))

    def test_a_pr_touching_trust_files_needs_owner_approval(self):
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "owner-user"}
        reasons = gate.safety_refusals(_Forge(), pr, [".github/workflows/ci.yml"])
        self.assertTrue(any("needs owner approval" in r for r in reasons))

    def test_an_ordinary_owner_pr_with_a_capability_claim_has_no_refusals(self):
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "owner-user",
              "body": "Backlog: F-100\nNow possible: a user prices by unit.\nProof: python -m unittest runtime.tests.test_cosmos_gate"}
        self.assertEqual(gate.safety_refusals(_Forge(), pr, ["src/pricing/price.py"]), [])

    def test_a_pr_without_a_capability_claim_is_refused(self):
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "owner-user", "body": ""}
        reasons = gate.safety_refusals(_Forge(), pr, ["src/pricing/price.py"])
        self.assertTrue(reasons and all("no capability claimed" in r for r in reasons))

    def test_the_proof_line_must_name_a_command(self):
        # the claim format is checked here; a Proof that names no required check is refused by the backlog checks
        self.assertEqual(gate.capability_refusals({"body": "Backlog: F-100\nNow possible: x\nProof: looks good"}), [])
        self.assertEqual(gate.capability_refusals({"body": "Backlog: F-100\nNow possible: x\nProof: python -m unittest x"}), [])

    def test_a_gate_owned_pr_is_not_asked_for_a_claim(self):
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "owner-user", "head_ref": gate.LESSON_BRANCH, "body": ""}
        self.assertEqual(gate.safety_refusals(_Forge(), pr, [gate.MEMORY_FILE], owned=True), [])

    def test_a_code_change_pushed_to_the_lessons_branch_is_refused_without_a_claim(self):
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "owner-user", "head_ref": gate.LESSON_BRANCH, "body": ""}
        reasons = gate.safety_refusals(_Forge(), pr, ["src/pricing/price.py"], owned=False)
        self.assertTrue(reasons and "no capability claimed" in reasons[0])

    def test_model_checks_run_only_on_demand(self):
        import subprocess as real_subprocess
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-ondemand-")
        self.addCleanup(temp.cleanup)
        real_subprocess.run(["git", "init", "-q", temp.name], check=True)
        steps = [{"name": "model:x", "class": "model", "kind": "advisory", "on_demand": True, "argv": ["false"]}]
        results = gate.run_checks({}, steps, Path(temp.name), time.time() + 60, Path(temp.name), with_model=False)
        model = [r for r in results if r["name"] == "model:x"][0]
        self.assertEqual(model["status"], "skipped")
        self.assertIn("--with-model", model["tail"])


class SelectionAndVerdictTests(unittest.TestCase):
    def test_steps_are_selected_by_the_changed_areas(self):
        names = [s["name"] for s in gate.select_steps(PROFILE, ["src/pricing/price.py"])]
        self.assertEqual(names, ["compile", "tests/test_pricing.py", "model:recall"])
        names = [s["name"] for s in gate.select_steps(PROFILE, ["docs/readme.md"])]
        self.assertEqual(names, ["compile"])

    def test_a_failing_required_check_fails_the_verdict(self):
        results = [{"name": "compile", "kind": "required", "status": "pass"},
                   {"name": "tests/test_pricing.py", "kind": "required", "status": "fail"}]
        verdict, reasons = gate.verdict_of(results, [])
        self.assertEqual(verdict, gate.FAILURE)
        self.assertIn("tests/test_pricing.py", reasons[0])

    def test_an_advisory_failure_never_blocks(self):
        results = [{"name": "compile", "kind": "required", "status": "pass"},
                   {"name": "model:recall", "kind": "advisory", "status": "fail"}]
        self.assertEqual(gate.verdict_of(results, [])[0], gate.SUCCESS)

    def test_a_skipped_required_check_does_not_block(self):
        results = [{"name": "real-projects", "kind": "required", "status": "skipped"}]
        self.assertEqual(gate.verdict_of(results, [])[0], gate.SUCCESS)

    def test_a_timeout_in_a_required_check_fails(self):
        results = [{"name": "tests/test_slow.py", "kind": "required", "status": "timeout"}]
        self.assertEqual(gate.verdict_of(results, [])[0], gate.FAILURE)

    def test_the_verdict_is_a_function_of_the_required_results(self):
        results = [{"name": "compile", "kind": "required", "status": "pass"},
                   {"name": "model:recall", "kind": "advisory", "status": "timeout"}]
        self.assertEqual(gate.verdict_of(results, []), gate.verdict_of(list(results), []))


class ExecutedPathSelectionTests(unittest.TestCase):
    """X-134: a check is re-run when a file it EXECUTES changes, derived from cosmos_gate_backlog.proof_keys(argv),
    so a proof cannot be edited without being executed. This is additive to when_changed: a PR that edits no executed
    path selects exactly what it selected before."""

    PROFILE = {
        "required": [
            {"name": "compile", "always": True, "argv": ["python", "-m", "compileall", "-q", "tools"]},
            {"name": "test:test_cosmos_watchdog", "when_changed": ["tools/cosmos_watchdog"],
             "argv": ["python", "-m", "unittest", "runtime.tests.test_cosmos_watchdog"]},
            {"name": "demo:vault", "when_changed": ["tools/cosmos_vault"],
             "argv": ["python", "scripts/demo/vault_demo.py"]},
            # Executed-path selection without a when_changed trigger: the power-shell demo is executed
            # directly from argv, so editing it must re-run the check.
            {"name": "demo:w_watchdog -NoModel",
             "argv": ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                      "scripts/demo/w_watchdog.ps1", "-NoModel"]},
        ],
        "advisory": [],
    }

    def test_a_change_to_an_executed_test_module_selects_that_test(self):
        names = [s["name"] for s in gate.select_steps(self.PROFILE, ["runtime/tests/test_cosmos_watchdog.py"])]
        self.assertIn("test:test_cosmos_watchdog", names, names)
        self.assertNotIn("demo:vault", names, names)

    def test_a_change_to_an_executed_demo_script_selects_that_demo(self):
        names = [s["name"] for s in gate.select_steps(self.PROFILE, ["scripts/demo/vault_demo.py"])]
        self.assertIn("demo:vault", names, names)
        self.assertNotIn("test:test_cosmos_watchdog", names, names)

    def test_a_change_to_an_executed_powershell_demo_selects_that_check(self):
        names = [s["name"] for s in gate.select_steps(self.PROFILE, ["scripts/demo/w_watchdog.ps1"])]
        self.assertIn("demo:w_watchdog -NoModel", names, names)
        self.assertNotIn("demo:vault", names, names)
        self.assertNotIn("test:test_cosmos_watchdog", names, names)

    def test_a_change_to_no_executed_path_selects_exactly_as_before(self):
        before = [s["name"] for s in gate.select_steps(self.PROFILE, ["docs/readme.md"])]
        self.assertEqual(before, ["compile"])
        # A path that is neither a when_changed trigger nor an executed path stays invisible.
        self.assertEqual([s["name"] for s in gate.select_steps(self.PROFILE, ["src/pricing/price.py"])], ["compile"])


class ProtectionAndHoldoutTests(unittest.TestCase):
    def test_the_protection_call_makes_only_cosmos_gate_required(self):
        call = gate.protect_call("owner/repo")
        self.assertEqual(call["body"]["required_status_checks"]["contexts"], ["cosmos/gate"])
        self.assertIn("branches/main/protection", " ".join(call["argv"]))

    def test_holdout_cases_must_have_the_required_fields(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-test-")
        self.addCleanup(temp.cleanup)
        bad = Path(temp.name) / "bad.json"
        bad.write_text(json.dumps([{"id": "x", "kind": "binding"}]), encoding="utf-8")
        with mock.patch.dict(os.environ, isolated_gate_env(temp.name)):
            with self.assertRaises(ValueError):
                holdout.add_cases(bad)
            good = Path(temp.name) / "good.json"
            good.write_text(json.dumps([{"id": "h1", "kind": "binding", "project": "p", "task": "t",
                                         "expect": ["x"]}]), encoding="utf-8")
            self.assertEqual(holdout.add_cases(good), 1)
            self.assertEqual(holdout.add_cases(good), 0)  # the same case is never added twice
            self.assertTrue((Path(temp.name) / "holdout" / "cases.json").is_file())

    def test_the_holdout_store_is_outside_the_repository(self):
        with mock.patch.dict(os.environ, {"COSMOS_GATE_HOME": "/some/home/.cosmos/gate"}):
            store = holdout.holdout_store()
        self.assertNotIn(str(Path(__file__).resolve().parents[2]), str(store))

    def test_copy_candidate_invalid_root_fails_closed(self):
        """copy_candidate with a non-existent root fails closed without touching the destination."""
        dest = Path(tempfile.mkdtemp(prefix="cosmos-gate-copy-dest-")) / "workspace"
        copy, why = holdout.copy_candidate("/nonexistent/path/that/does/not/exist", dest)
        self.assertIsNone(copy)
        self.assertEqual(why, "the candidate's tools/ could not be found")
        self.assertFalse(dest.exists())

    def test_copy_candidate_explicit_root_takes_precedence_over_cwd(self):
        """An explicit candidate_root takes precedence over cwd/tools (legacy fallback).
        The two roots carry different contents; the copied content must be the explicit
        root's content, not cwd's."""
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-root-precedence-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "root"
        root.mkdir()
        (root / "tools").mkdir()
        (root / "tools" / "cosmos_bind.py").write_text(
            "ROOT_CONTENT", encoding="utf-8")
        cwd_dir = Path(temp.name) / "cwd"
        cwd_dir.mkdir()
        (cwd_dir / "tools").mkdir()
        (cwd_dir / "tools" / "cosmos_bind.py").write_text(
            "CWD_CONTENT", encoding="utf-8")
        dest = Path(temp.name) / "dest"
        previous = Path.cwd()
        try:
            os.chdir(cwd_dir)
            copy, why = holdout.copy_candidate(str(root), dest)
        finally:
            os.chdir(previous)
        self.assertIsNotNone(copy, why)
        copied = (copy / "tools" / "cosmos_bind.py").read_text(encoding="utf-8")
        self.assertEqual(copied, "ROOT_CONTENT")
        self.assertNotEqual(copied, "CWD_CONTENT")

    def test_a_namespace_candidate_tools_still_wins_over_a_regular_package_later_on_sys_path(self):
        """X-169: a candidate whose tools/ has no __init__.py (a namespace package) must still be the module the
        historical binder imports when a regular tools package exists later on sys.path. The disposable copy is made
        a regular package (empty __init__.py) so it wins at sys.path[0]; the source candidate is untouched and the
        origin check still proves the binder ran from the copy."""
        from tools import cosmos_proc as subprocess
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-copy-shadow-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        candidate = root / "candidate"
        (candidate / "tools").mkdir(parents=True)
        (candidate / "tools" / "cosmos_bind.py").write_text(
            "def bind(project, task):\n"
            "    return {'status': 'success', 'items': [{'ref': 'candidate-copy'}], "
            "'anchors': [{'ref': 'candidate-copy'}], 'excluded': {'count': 0, 'reasons': {}}}\n",
            encoding="utf-8")
        # A regular tools package later on sys.path, exactly like an installed cosmos-platform wheel.
        shadow = root / "shadow"
        (shadow / "tools").mkdir(parents=True)
        (shadow / "tools" / "__init__.py").write_text("", encoding="utf-8")
        (shadow / "tools" / "cosmos_bind.py").write_text(
            "def bind(project, task):\n"
            "    return {'status': 'success', 'items': [{'ref': 'site-shadow'}], "
            "'anchors': [{'ref': 'site-shadow'}], 'excluded': {'count': 0, 'reasons': {}}}\n",
            encoding="utf-8")
        project = root / "project"
        project.mkdir()
        dest = root / "workspace"
        copied, why = holdout.copy_candidate(str(candidate), dest)
        self.assertEqual(copied, dest)
        self.assertEqual(why, "")
        self.assertFalse((candidate / "tools" / "__init__.py").exists(), "the source candidate is never modified")
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", holdout.BINDER_CHILD, str(copied), str(project),
             "state the fixture", str(shadow)],
            cwd=str(copied), capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
        reported = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual([item["ref"] for item in reported["items"]], ["candidate-copy"])
        self.assertTrue((dest / "tools" / "__init__.py").is_file(), "the disposable copy must be a regular package")

    def test_run_case_protected_mode_missing_candidate_root_refuses(self):
        """Protected dispatch with missing candidate_root refuses before running the candidate."""
        from tools import cosmos_vault as vault
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-protected-")
        self.addCleanup(temp.cleanup)
        with mock.patch.object(vault, "restricted_dispatch_required", return_value=True):
            case = {"id": "c1", "kind": "binding", "project": str(temp.name), "task": "t", "expect": []}
            scratch = Path(tempfile.mkdtemp(prefix="cosmos-gate-scratch-"))
            try:
                status, reason = holdout.run_case(case, scratch, candidate_root=None)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        self.assertEqual(status, "fail")
        self.assertIn("protected dispatch requires a candidate root", reason)


class ProfileTrustTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-profile-")
        self.addCleanup(temp.cleanup)
        env = mock.patch.dict(os.environ, isolated_gate_env(temp.name))
        env.start()
        self.addCleanup(env.stop)

    def test_a_compile_only_profile_is_too_weak(self):
        weak = {"required": [{"name": "compile", "class": "compile", "always": True, "argv": ["true"]}]}
        self.assertTrue(any("compile alone" in p for p in gate.profile_problems(weak)))

    def test_an_empty_required_set_is_too_weak(self):
        self.assertTrue(gate.profile_problems({"required": []}))

    def test_the_strict_profile_carries_the_superseding_real_project_memory(self):
        """X-169: strict_profile() must carry the active agent-web-graph memory the owner approved
        (mem:a563a1a0a3e154ea), so a service restart cannot rebuild the profile with the superseded
        mem:d9b9407bd165ad56 and silently judge the real project against an expectation that is no longer true."""
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        project = profile["real_projects"][0]
        self.assertEqual(project["path"], str(Path.home() / "agent-web-graph"))
        self.assertEqual(project["expect"], ["mem:a563a1a0a3e154ea"])
        self.assertNotIn("mem:d9b9407bd165ad56", project["expect"])

    def test_a_strict_profile_needs_the_demos_the_guard_and_the_holdout(self):
        strict = {"strict": True, "holdout": None, "required": [
            {"name": "compile", "class": "compile", "always": True, "argv": ["true"]},
            {"name": "test:x", "class": "test", "argv": ["true"]}]}
        problems = " ".join(gate.profile_problems(strict))
        for needed in ("demo:m2_attach", "demo:m3_bind", "demo:m4_remember", "repo-write guard", "holdout"):
            self.assertIn(needed, problems)

    def test_the_hash_changes_when_the_profile_changes(self):
        base = {"required": [{"name": "t", "class": "test", "argv": ["true"]}]}
        edited = {"required": []}
        self.assertEqual(gate.profile_hash(base), gate.profile_hash(dict(base)))
        self.assertNotEqual(gate.profile_hash(base), gate.profile_hash(edited))

    def test_an_approved_profile_hash_stops_being_approved_after_an_edit(self):
        base = {"required": [{"name": "t", "class": "test", "argv": ["true"]}]}
        sha = gate.profile_hash(base)
        self.assertFalse(gate.profile_approved("o/r", sha))
        gate.approve_profile("o/r", sha, "owner")
        self.assertTrue(gate.profile_approved("o/r", sha))
        self.assertFalse(gate.profile_approved("o/r", gate.profile_hash({"required": []})))

    def test_the_vault_bundle_demo_is_pinned_to_a_durable_reviewed_bundle_not_temp(self):
        """F-009: demo:vault_bundle names a durable proof-inputs bundle built from merged main, never a %TEMP% file that
        can be deleted; its script, checks, scope and timeout are unchanged."""
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        step = next(s for s in profile["required"] if s["name"] == "demo:vault_bundle")
        argv = step["argv"]
        path = Path(argv[argv.index("--bootstrap-inputs") + 1])
        expected = Path.home() / ".cosmos" / "gate" / "proof-inputs" / "af1ea51" / "cosmos-vault-proof.json"
        self.assertEqual(argv[1], "scripts/demo/vault_bundle.py")
        self.assertEqual(path, expected)
        self.assertNotEqual(str(expected).lower(), str(Path(tempfile.gettempdir())).lower())
        self.assertNotIn("temp", [part.lower() for part in path.parts], "the proof file is under %TEMP%")
        digest = argv[argv.index("--bootstrap-inputs-sha256") + 1]
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest, hashlib.sha256(expected.read_bytes()).hexdigest())
        self.assertEqual(step["timeout_s"], 2400)
        self.assertEqual(step["when_changed"], ["tools/cosmos_vault_bundle", "tools/cosmos_vault_install",
                                                "tools/cosmos_vault_service", "scripts/demo/vault_bundle",
                                                "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"])
        names = [s["name"] for s in profile["required"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("demo:vault_bundle_offline", names)

    def test_the_checks_a_delivery_pr_proves_with_are_registered_before_it_and_never_twice(self):
        """X-045: the live gate judges a PR with main's profile, so the checks that a PR's Proof names must already be in
        it. Each is selected by a change to its own code, and a name is never registered twice."""
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        names = [step["name"] for step in profile["required"]]
        self.assertEqual(len(names), len(set(names)), "a check name is registered twice")
        wanted = {
            "demo:ask": ("scripts/demo/ask.py", "tools/cosmos_ask.py"),
            "test:test_cosmos_ask": ("runtime/tests/test_cosmos_ask.py", "tools/cosmos_ask.py"),
            "demo:next": ("scripts/demo/next.py", "tools/cosmos_next.py"),
            "test:test_cosmos_next": ("runtime/tests/test_cosmos_next.py", "tools/cosmos_next.py"),
            "demo:report": ("scripts/demo/report.py", "tools/cosmos_report.py"),
            "test:test_cosmos_report": ("runtime/tests/test_cosmos_report.py", "tools/cosmos_report.py"),
            "demo:u_safety": ("scripts/demo/u_safety.py", "tools/cosmos_safety.py"),
            "test:test_cosmos_safety": ("runtime/tests/test_cosmos_safety.py", "tools/cosmos_safety.py"),
            "test:test_cosmos_packaging_billing_gate": (
                "runtime/tests/test_cosmos_packaging_billing_gate.py", "tools/cosmos_packaging_billing_gate.py"),
        }
        steps = {step["name"]: step for step in profile["required"]}
        for name, (module, code) in wanted.items():
            self.assertIn(name, steps)
            self.assertEqual(steps[name]["module"], module)
            self.assertIn(name, [s["name"] for s in gate.select_steps(profile, [code])], f"{code} does not select {name}")
            self.assertNotIn(name, [s["name"] for s in gate.select_steps(profile, ["docs/readme.md"])])
        packaging_name = "test:test_cosmos_packaging_billing_gate"
        packaging = steps[packaging_name]
        self.assertEqual(packaging["argv"],
                         ["python", "-m", "unittest", "runtime.tests.test_cosmos_packaging_billing_gate"])
        self.assertEqual(packaging["timeout_s"], 900)
        self.assertIn(packaging_name, [s["name"] for s in gate.select_steps(
            profile, ["runtime/tests/test_cosmos_packaging_billing_gate.py"])])
        before = copy.deepcopy(profile)
        before["required"] = [step for step in before["required"] if step["name"] != packaging_name]
        self.assertEqual(len(before["required"]), len(profile["required"]) - 1)
        self.assertEqual(profile_rules.weakenings(before, profile), [], "the registration must be additive only")

    def test_a_change_to_the_restricted_worker_runs_the_dispatch_suite(self):
        """X-133: the dispatch suite runs every step through tools/cosmos_vault_worker, so a change to the worker must
        select it. PR #529 changed the worker while this check's when_changed named only tools/cosmos_gate, and the suite
        that would have exercised the change never ran."""
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        steps = {step["name"]: step for step in profile["required"]}
        self.assertIn("test:test_cosmos_gate", steps)
        self.assertIn("tools/cosmos_vault_worker", steps["test:test_cosmos_gate"]["when_changed"])
        for code in ("tools/cosmos_vault_worker.py", "tools/cosmos_gate.py"):
            self.assertIn("test:test_cosmos_gate", [s["name"] for s in gate.select_steps(profile, [code])], code)
        self.assertNotIn("test:test_cosmos_gate",
                         [s["name"] for s in gate.select_steps(profile, ["docs/readme.md"])])

    def test_a_change_to_the_gate_service_or_git_hooks_tests_runs_git_hooks_suite(self):
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        steps = {step["name"]: step for step in profile["required"]}
        self.assertIn("test:test_cosmos_git_hooks", steps)
        for path in ("tools/cosmos_gate_service.py", "runtime/tests/test_cosmos_git_hooks.py"):
            self.assertIn("test:test_cosmos_git_hooks", [s["name"] for s in gate.select_steps(profile, [path])], path)
        self.assertNotIn("test:test_cosmos_git_hooks",
                         [s["name"] for s in gate.select_steps(profile, ["docs/readme.md"])])
        before = copy.deepcopy(profile)
        before_step = next(s for s in before["required"] if s["name"] == "test:test_cosmos_git_hooks")
        before_step["when_changed"] = ["tools/cosmos_git_hooks", "tools/cosmos_wrong_direction",
                                       "tools/cosmos_setup", "tools/cosmos_self_repair"]
        self.assertEqual(profile_rules.weakenings(before, profile), [])

    def test_a_mapped_module_missing_at_the_pr_head_is_not_applicable(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-wt-")
        self.addCleanup(temp.cleanup)
        step = {"name": "test:x", "class": "test", "kind": "required", "module": "runtime/tests/absent.py",
                "argv": ["true"]}
        results = gate.run_checks({}, [step], Path(temp.name), time.time() + 60, Path(temp.name))
        self.assertEqual(results[0]["status"], "not-applicable")
        self.assertEqual(gate.verdict_of([results[0], {"name": "c", "kind": "required", "class": "compile",
                                                        "status": "pass"}], [])[0], gate.SUCCESS)

    def test_the_stub_model_session_demo_is_registered_before_the_pr_that_brings_it(self):
        """X-072: the live gate judges a PR with main's profile, so demo:learn_session_stub must already be in it. It is
        selected by a change to the learning, setup or self-repair code or to the demo, and never registered twice."""
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        names = [step["name"] for step in profile["required"]]
        self.assertEqual(len(names), len(set(names)), "a check name is registered twice")
        steps = {step["name"]: step for step in profile["required"]}
        step = steps["demo:learn_session_stub"]
        self.assertEqual(step["module"], "scripts/demo/learn_session_stub.py")
        self.assertEqual(step["argv"], ["python", "scripts/demo/learn_session_stub.py"])
        for code in ("tools/cosmos_learn.py", "tools/cosmos_setup.py", "tools/cosmos_self_repair.py",
                     "scripts/demo/learn_session.py", "scripts/demo/learn_session_stub.py"):
            self.assertIn("demo:learn_session_stub", [s["name"] for s in gate.select_steps(profile, [code])], code)
        self.assertNotIn("demo:learn_session_stub", [s["name"] for s in gate.select_steps(profile, ["docs/readme.md"])])
        self.assertNotIn("model:learn_session", names)  # the model-backed form is advisory, never required

    def test_the_continuity_hook_test_is_registered_before_the_pr_that_brings_it(self):
        """X-115: the live gate judges a PR with main's profile, so test:test_cosmos_continuity_hook must already be in it.
        It is selected by changes to tools/cosmos_session_start.py, tools/cosmos_continuity_wrapper.py, or
        runtime/tests/test_cosmos_continuity_hook, and never registered twice."""
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        names = [step["name"] for step in profile["required"]]
        self.assertEqual(len(names), len(set(names)), "a check name is registered twice")
        steps = {step["name"]: step for step in profile["required"]}
        self.assertIn("test:test_cosmos_continuity_hook", steps)
        step = steps["test:test_cosmos_continuity_hook"]
        self.assertEqual(step["module"], "runtime/tests/test_cosmos_continuity_hook.py")
        for code in ("tools/cosmos_session_start.py", "tools/cosmos_continuity_wrapper.py",
                     "runtime/tests/test_cosmos_continuity_hook"):
            self.assertIn("test:test_cosmos_continuity_hook",
                          [s["name"] for s in gate.select_steps(profile, [code])], code)
        self.assertNotIn("test:test_cosmos_continuity_hook",
                         [s["name"] for s in gate.select_steps(profile, ["docs/readme.md"])])

    def test_the_serving_hooks_test_is_registered_before_the_pr_that_brings_it(self):
        """X-125: the live gate judges a PR with main's profile, so test:test_cosmos_serving_hooks must already be in it.
        The new check is present and required, selected by changes to tools/cosmos_serving, tools/cosmos_setup, or
        runtime/tests/test_cosmos_serving_hooks, and every check that was there before is still there unchanged."""
        from tools import cosmos_gate_service as service
        from tools import cosmos_gate_profile as profile_rules
        profile = service.strict_profile("python")
        names = [step["name"] for step in profile["required"]]
        self.assertEqual(len(names), len(set(names)), "a check name is registered twice")
        steps = {step["name"]: step for step in profile["required"]}

        # 1. The new check is present and required
        self.assertIn("test:test_cosmos_serving_hooks", steps)
        step = steps["test:test_cosmos_serving_hooks"]
        self.assertEqual(step["class"], "test")
        self.assertEqual(step["module"], "runtime/tests/test_cosmos_serving_hooks.py")
        self.assertEqual(step["argv"], ["python", "-m", "unittest", "runtime.tests.test_cosmos_serving_hooks"])
        for code in ("tools/cosmos_serving", "tools/cosmos_setup", "runtime/tests/test_cosmos_serving_hooks"):
            self.assertIn("test:test_cosmos_serving_hooks",
                          [s["name"] for s in gate.select_steps(profile, [code])], code)
        self.assertNotIn("test:test_cosmos_serving_hooks",
                         [s["name"] for s in gate.select_steps(profile, ["docs/readme.md"])])

        # 2. Every check that was there before is still there unchanged
        before = {
            "strict": profile.get("strict", True),
            "required": [s for s in profile["required"] if s["name"] != "test:test_cosmos_serving_hooks"],
            "advisory": profile.get("advisory", []),
        }
        weakenings = profile_rules.weakenings(before, profile)
        self.assertEqual(weakenings, [], f"adding the check introduced weakenings: {weakenings}")

        live_path = Path.home() / ".cosmos" / "gate" / "profile.json"
        if not live_path.is_file():
            live_path = gate.gate_home() / "profile.json"
        if live_path.is_file():
            live_prof = json.loads(live_path.read_text(encoding="utf-8"))
            live_required = [s["name"] for s in live_prof.get("required", [])]
            for req_name in live_required:
                self.assertIn(req_name, steps, f"check {req_name} from live profile is missing from main's profile")

    def test_main_profile_is_a_superset_of_the_live_gate_profile(self):
        """X-116: main's profile must register demo:x020_load, test:test_cosmos_gate_load, test:test_cosmos_gate_skip,
        test:test_cosmos_enforce, and must name every check in the live gate profile at ~/.cosmos/gate/profile.json."""
        from tools import cosmos_gate_service as service
        profile = service.strict_profile("python")
        names = [step["name"] for step in profile["required"]]
        self.assertEqual(len(names), len(set(names)), "a check name is registered twice")
        steps = {step["name"]: step for step in profile["required"]}

        # 1. Assert all 4 are registered
        wanted = {
            "demo:x020_load": ("scripts/demo/x020_load.py", "scripts/demo/x020_load.py"),
            "test:test_cosmos_gate_load": ("runtime/tests/test_cosmos_gate_load.py", "runtime/tests/test_cosmos_gate_load.py"),
            "test:test_cosmos_gate_skip": ("runtime/tests/test_cosmos_gate_skip.py", "runtime/tests/test_cosmos_gate_skip.py"),
            "test:test_cosmos_enforce": ("runtime/tests/test_cosmos_enforce.py", "runtime/tests/test_cosmos_enforce.py"),
        }
        for name, (module, code) in wanted.items():
            self.assertIn(name, steps, f"{name} is not registered in strict_profile")
            self.assertEqual(steps[name]["module"], module)
            self.assertIn(name, [s["name"] for s in gate.select_steps(profile, [code])], f"{code} does not select {name}")
            self.assertNotIn(name, [s["name"] for s in gate.select_steps(profile, ["docs/readme.md"])])

        # 2. Assert that main's profile names every check in the live profile
        live_path = Path.home() / ".cosmos" / "gate" / "profile.json"
        if not live_path.is_file():
            live_path = gate.gate_home() / "profile.json"
        if live_path.is_file():
            live_prof = json.loads(live_path.read_text(encoding="utf-8"))
            live_required = [step["name"] for step in live_prof.get("required", [])]
            missing_from_main = [name for name in live_required if name not in steps]
            self.assertEqual(missing_from_main, [], f"main's profile is missing checks from the live profile: {missing_from_main}")
        self.assertIn("demo:vault_bundle_offline", steps)

    def test_gate_run_demo_reuses_unchanged_sections_and_keeps_2400s_timeout(self):
        """X-124 (card a71ecbc679d1, option A): demo:g_gate_run keeps its 2400 s timeout and required check set,
        and reuses unchanged demo sections via F-015 (cosmos_gate_fast) when backlog/handover or other sections change."""
        import ast
        from tools import cosmos_gate_fast as fast
        from tools import cosmos_gate_service as service

        profile = service.strict_profile("python")
        self.assertEqual(profile.get("budget_seconds"), 5400)
        demos = [step for step in profile["required"] if step.get("class") == "demo"]
        for d in demos:
            self.assertEqual(d.get("timeout_s"), 2400, f"{d['name']} timeout is not 2400")

        demo_path = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "g_gate_run.py"
        tree = ast.parse(demo_path.read_text(encoding="utf-8"))
        nodes = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        assigns = [node for node in tree.body if isinstance(node, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id in ("_BASE_SECTION_INPUTS", "_GATE_HEAVY_JOBS")
                           for t in node.targets)]
        for req in ("run_section", "section_inputs", "is_gate_run", "section_reuse_store", "section_gate_hashes", "_with_gate_home"):
            self.assertIn(req, nodes)
        self.assertEqual(len(assigns), 2, "_BASE_SECTION_INPUTS and _GATE_HEAVY_JOBS must be defined in g_gate_run.py")

        with tempfile.TemporaryDirectory(prefix="cosmos-x124-") as td:
            from contextlib import contextmanager as _contextmanager
            from tools import cosmos_gate_runtime as runtime
            base_dir = Path(td)
            outer_home = base_dir / "gate-home"
            runtime_dir = outer_home / "runtime" / "code"
            runtime_dir.mkdir(parents=True, exist_ok=True)
            job_dir = base_dir / "cosmos-gate-job-test"
            worktree = job_dir / "wt"
            (worktree / "tools").mkdir(parents=True, exist_ok=True)
            (worktree / "tools" / "cosmos.py").write_text("import tools.cosmos_attach\n", encoding="utf-8")
            (worktree / "tools" / "cosmos_attach.py").write_text("import tools.cosmos_developer_world\n", encoding="utf-8")
            (worktree / "tools" / "cosmos_developer_world.py").write_text("X = 1\n", encoding="utf-8")
            (worktree / "tools" / "cosmos_gate.py").write_text("G = 1\n", encoding="utf-8")
            printed: list[tuple[str, bool, str]] = []
            ns: dict[str, Any] = {
                "sys": sys,
                "os": os,
                "json": json,
                "hashlib": hashlib,
                "Path": Path,
                "REPO": worktree,
                "OUTER_GATE_HOME": outer_home,
                "fast": fast,
                "gate": gate,
                "runtime": runtime,
                "_contextmanager": _contextmanager,
                "_SECTION_REPORTS": None,
                "_SHARED_HELPERS": ("helper_a", "section_inputs", "is_gate_run", "section_reuse_store", "section_gate_hashes"),
                "_FUNC_SOURCES": {"sec_one": "def sec_one(): pass", "helper_a": "def helper_a(): pass",
                                  "section_inputs": "def section_inputs(): pass",
                                  "is_gate_run": "def is_gate_run(): pass",
                                  "section_reuse_store": "def section_reuse_store(): pass",
                                  "section_gate_hashes": "def section_gate_hashes(): pass"},
            }

            def fake_report(name: str, passed: bool, detail: str = "") -> None:
                if ns["_SECTION_REPORTS"] is not None:
                    ns["_SECTION_REPORTS"].append({"name": name, "passed": bool(passed), "detail": detail})
                printed.append((name, passed, detail))

            ns["report"] = fake_report
            fn_nodes = [nodes[k] for k in ("_with_gate_home", "is_gate_run", "section_reuse_store",
                                           "section_gate_hashes", "section_inputs", "run_section")]
            exec(compile(ast.Module(body=[*assigns, *fn_nodes], type_ignores=[]), str(demo_path), "exec"), ns)
            run_section = ns["run_section"]
            section_inputs = ns["section_inputs"]
            is_gate_run = ns["is_gate_run"]
            section_reuse_store = ns["section_reuse_store"]
            section_gate_hashes = ns["section_gate_hashes"]

            runs = 0

            def sec_one():
                nonlocal runs
                runs += 1
                fake_report("H-99 demo assertion", True, "ok")
                return {"count": 1}

            entries_v1 = [
                ("tools/cosmos.py", "1" * 40),
                ("tools/cosmos_attach.py", "2" * 40),
                ("tools/cosmos_developer_world.py", "3" * 40),
                ("tools/cosmos_gate.py", "a" * 40),
                ("docs/backlog.json", "b" * 40),
                ("docs/handover.json", "c" * 40),
            ]
            expanded_inputs = section_inputs(entries_v1)
            self.assertIn("tools/cosmos.py", expanded_inputs)
            self.assertIn("tools/cosmos_attach.py", expanded_inputs)
            self.assertIn("tools/cosmos_developer_world.py", expanded_inputs)
            interp = {"kind": "python", "version": "3.12"}

            # 0. Trust boundary: an entry written outside a gate run goes to reuse-local and is NEVER a hit inside a gate run
            local_env: dict[str, str] = {}
            gate_env = {fast.HEAVY_ENV: "gate once", runtime.ENV: str(runtime_dir)}
            self.assertFalse(is_gate_run(env=local_env, repo=worktree))
            self.assertTrue(is_gate_run(env=gate_env, repo=worktree))
            local_store = section_reuse_store(outer_home, env=local_env, repo=worktree)
            gate_store = section_reuse_store(outer_home, env=gate_env, repo=worktree)
            self.assertEqual(local_store.name, "reuse-local")
            self.assertEqual(gate_store.name, "reuse")
            self.assertNotEqual(local_store, gate_store)

            with mock.patch.object(gate, "reuse_trust_context", return_value="trust-ctx-1"):
                local_hashes = section_gate_hashes(worktree, outer_home, env=local_env)
                gate_hashes = section_gate_hashes(worktree, outer_home, env=gate_env)

            run_section("h99", ["tools/cosmos_gate"], sec_one, repo_head="1" * 40,
                        repo_entries=entries_v1, repo_gate_hashes=local_hashes, repo_interpreter=interp,
                        reuse_store=local_store, in_gate=False)
            self.assertEqual(runs, 1)
            # Even if all local cache files are copied into the gate store, the gate run does NOT hit them
            gate_store.mkdir(parents=True, exist_ok=True)
            for f in local_store.glob("*.json"):
                shutil.copy2(f, gate_store / f.name)

            # 1. Cold gate run executes sec_one fresh (local entry is not a hit inside the gate) and stores in gate_store
            printed.clear()
            meta1 = run_section("h99", ["tools/cosmos_gate"], sec_one, repo_head="1" * 40,
                                repo_entries=entries_v1, repo_gate_hashes=gate_hashes, repo_interpreter=interp,
                                reuse_store=gate_store, in_gate=True)
            self.assertEqual(runs, 2, "entry written outside a gate run must not be a hit inside the gate")
            self.assertEqual(meta1, {"count": 1})
            self.assertEqual(printed, [("H-99 demo assertion", True, "ok")])

            # 2. Changing docs/backlog.json, docs/handover.json, or another section's AST reuses sec_one inside the gate
            printed.clear()
            ns["_FUNC_SOURCES"]["sec_two"] = "def sec_two(): pass"
            entries_v2 = [
                ("tools/cosmos.py", "1" * 40),
                ("tools/cosmos_attach.py", "2" * 40),
                ("tools/cosmos_developer_world.py", "3" * 40),
                ("tools/cosmos_gate.py", "a" * 40),
                ("docs/backlog.json", "d" * 40),
                ("docs/handover.json", "e" * 40),
            ]
            meta2 = run_section("h99", ["tools/cosmos_gate"], sec_one, repo_head="2" * 40,
                                repo_entries=entries_v2, repo_gate_hashes=gate_hashes, repo_interpreter=interp,
                                reuse_store=gate_store, in_gate=True)
            self.assertEqual(runs, 2, "unchanged section should be reused from F-015 store inside gate")
            self.assertEqual(meta2, {"count": 1})
            self.assertEqual(printed, [("H-99 demo assertion", True, "ok")])

            # 3. Changing tools/cosmos.py (or a module it loads) invalidates the cache and re-runs the section
            printed.clear()
            entries_v3 = [
                ("tools/cosmos.py", "9" * 40),
                ("tools/cosmos_attach.py", "2" * 40),
                ("tools/cosmos_developer_world.py", "3" * 40),
                ("tools/cosmos_gate.py", "a" * 40),
                ("docs/backlog.json", "d" * 40),
                ("docs/handover.json", "e" * 40),
            ]
            run_section("h99", ["tools/cosmos_gate"], sec_one, repo_head="3" * 40,
                        repo_entries=entries_v3, repo_gate_hashes=gate_hashes, repo_interpreter=interp,
                        reuse_store=gate_store, in_gate=True)
            self.assertEqual(runs, 3, "changing tools/cosmos.py must re-run the section")

            # 4. Changing a module transitively loaded by tools/cosmos.py also re-runs the section
            printed.clear()
            entries_v4 = [
                ("tools/cosmos.py", "9" * 40),
                ("tools/cosmos_attach.py", "2" * 40),
                ("tools/cosmos_developer_world.py", "8" * 40),
                ("tools/cosmos_gate.py", "a" * 40),
                ("docs/backlog.json", "d" * 40),
                ("docs/handover.json", "e" * 40),
            ]
            run_section("h99", ["tools/cosmos_gate"], sec_one, repo_head="4" * 40,
                        repo_entries=entries_v4, repo_gate_hashes=gate_hashes, repo_interpreter=interp,
                        reuse_store=gate_store, in_gate=True)
            self.assertEqual(runs, 4, "changing a module loaded by tools/cosmos.py must re-run the section")

            # 5. A failed fast.remember is reported via report(..., False, ...) instead of swallowed
            printed.clear()
            entries_v5 = [
                ("tools/cosmos.py", "7" * 40),
                ("tools/cosmos_attach.py", "2" * 40),
                ("tools/cosmos_developer_world.py", "8" * 40),
                ("tools/cosmos_gate.py", "f" * 40),
                ("docs/backlog.json", "d" * 40),
                ("docs/handover.json", "e" * 40),
            ]
            with mock.patch.object(fast, "remember", side_effect=OSError("disk full")):
                run_section("h99", ["tools/cosmos_gate"], sec_one, repo_head="5" * 40,
                            repo_entries=entries_v5, repo_gate_hashes=gate_hashes, repo_interpreter=interp,
                            reuse_store=gate_store, in_gate=True)
            self.assertEqual(runs, 5)
            self.assertTrue(any(name == "reuse remember (demo:g_gate_run:h99)" and not passed and "disk full" in detail
                                for name, passed, detail in printed),
                            f"failed fast.remember was not reported: {printed}")


class _StubWorker:
    """A stand-in for the installation's worker module: it records how the gate dispatched the step."""

    def __init__(self, outcome=None, error=None):
        self.calls = []
        self.outcome = outcome
        self.error = error

    def run_candidate(self, command, *, cwd, workspace, python, protected_root, dependency_dirs,
                      timeout=120, system_executables=None, max_output_bytes=8 * 1024 * 1024):
        self.calls.append({"command": command, "cwd": str(cwd), "workspace": str(workspace),
                           "python": str(python), "protected_root": str(protected_root)})
        if self.error:
            raise self.error
        result = gate.subprocess.CompletedProcess(command, 0, "ok output", "")
        result.evidence_dir = str(workspace)
        return result


class CandidateDispatchTests(unittest.TestCase):
    """The restricted-execution wiring (F-009): candidate steps dispatch through the installation's worker, a step the
    protocol cannot execute fails closed, and the historical path exists only where the protocol is not required."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-dispatch-")
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name) / "job"
        self.workspace.mkdir()
        self.step = {"name": "test:x", "kind": "required", "argv": [gate.sys.executable, "-c", "pass"]}
        vault_patch = mock.patch.dict(os.environ, {
            "COSMOS_VAULT_PROTECTED_ROOT": str(self.workspace / "bundle"),
            "COSMOS_VAULT_DEPENDENCIES": "",
            "COSMOS_VAULT_REQUIRED_PROTOCOL": "",
            "COSMOS_VAULT_INSTALL": "", "COSMOS_VAULT_SERVICE_SID": "", "COSMOS_VAULT_ACCEPTED_HOME": "",
        })
        vault_patch.start()
        self.addCleanup(vault_patch.stop)
        gate.vault._worker_cache.clear()
        self.addCleanup(gate.vault._worker_cache.clear)

    def install_stub(self, worker):
        gate.vault._worker_cache[gate.vault._worker_key()] = {"path": "stub", "module": worker, "why": None}

    def test_a_candidate_step_dispatches_through_the_worker(self):
        stub = _StubWorker()
        self.install_stub(stub)
        verdict = gate.run_step(self.step, self.workspace / "wt", 60, workspace=self.workspace)
        self.assertEqual(verdict["status"], "pass")
        self.assertIn("exit 0", verdict["tail"])
        self.assertEqual(stub.calls[0]["workspace"], str(self.workspace))
        self.assertEqual(stub.calls[0]["protected_root"], str(self.workspace / "bundle"))

    def test_a_step_the_protocol_cannot_execute_fails_closed(self):
        stub = _StubWorker(error=ValueError("candidate executable must come from the protected runtime bundle"))
        self.install_stub(stub)
        verdict = gate.run_step(self.step, self.workspace / "wt", 60, workspace=self.workspace)
        self.assertEqual(verdict["status"], "fail")
        self.assertIn("refused this step", verdict["tail"])

    def test_an_incomplete_installation_fails_closed_while_the_protocol_is_required(self):
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": gate.CANDIDATE_EXECUTION_PROTOCOL})
        patch.start()
        self.addCleanup(patch.stop)
        verdict = gate.run_step(self.step, self.workspace / "wt", 60, workspace=self.workspace)
        self.assertEqual(verdict["status"], "fail")
        self.assertIn("restricted dispatch is required", verdict["tail"])
        # a missing protected root fails closed too, even with a worker installed
        self.install_stub(_StubWorker())
        patch2 = mock.patch.dict(os.environ, {"COSMOS_VAULT_PROTECTED_ROOT": ""})
        patch2.start()
        self.addCleanup(patch2.stop)
        self.install_stub(_StubWorker())  # a different declaration looks up its own worker
        verdict = gate.run_step(self.step, self.workspace / "wt", 60, workspace=self.workspace)
        self.assertEqual(verdict["status"], "fail")
        self.assertIn("protected root", verdict["tail"])

    def test_without_an_installation_the_historical_path_remains(self):
        verdict = gate.run_step(self.step, self.workspace, 60)  # no worker, no required protocol
        self.assertEqual(verdict["status"], "pass")

    def test_the_marker_is_on_both_trusted_modules(self):
        self.assertEqual(gate.CANDIDATE_EXECUTION_PROTOCOL, holdout.CANDIDATE_EXECUTION_PROTOCOL)
        self.assertEqual(gate.CANDIDATE_EXECUTION_PROTOCOL, gate.vault.CANDIDATE_EXECUTION_PROTOCOL)

    def test_the_holdout_check_runs_the_trusted_parent_and_names_the_candidate_root(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-holdout-")
        self.addCleanup(temp.cleanup)
        cache = Path(temp.name) / "cache"
        cache.mkdir()
        worktree = Path(temp.name) / "wt"
        (worktree / "tools").mkdir(parents=True)  # a PR worktree that carries tools/
        cases = [{"id": "c1", "kind": "binding", "project": str(temp.name), "task": "t", "expect": ["x"]}]
        result = gate.run_builtin("holdout", "required", {"cases": cases}, worktree, time.time() + 120, cache)
        spec = json.loads((cache.parent / "cases-holdout.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["candidate_root"], str(worktree))
        counts = json.loads(result["tail"].split(" reasons:")[0])
        # no installation and the protocol is not required: the historical binder runs, and the check's tail says so
        self.assertEqual(counts["dispatch"], "historical (no installation)")

    def test_a_holdout_check_without_a_worker_fails_closed_when_the_protocol_is_required(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-holdout-")
        self.addCleanup(temp.cleanup)
        cache = Path(temp.name) / "cache"
        cache.mkdir()
        worktree = Path(temp.name) / "wt"
        (worktree / "tools").mkdir(parents=True)
        cases = [{"id": "c1", "kind": "binding", "project": str(temp.name), "task": "t", "expect": ["x"]}]
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": gate.CANDIDATE_EXECUTION_PROTOCOL,
                                             "COSMOS_VAULT_INSTALL": "", "COSMOS_VAULT_PROTECTED_ROOT": ""})
        patch.start()
        self.addCleanup(patch.stop)
        gate.vault._worker_cache.clear()
        self.addCleanup(gate.vault._worker_cache.clear)
        result = gate.run_builtin("holdout", "required", {"cases": cases}, worktree, time.time() + 120, cache)
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual(counts["blocked"], 1)  # no worker installed: blocked, and blocked is a failure
        self.assertEqual(result["status"], "fail")


class UnrestrictedStepTimeoutTests(unittest.TestCase):
    """A step that outlives its time on the historical (unrestricted) dispatch: the timeout stops and awaits the step and
    every process it started within the launcher's bounded cleanup, keeps what the step said on both streams, and leaves
    processes the step did not start alone. (demo:vault_linux at 8bb9a0c timed out and its docker-buildx grandchild kept
    running for hours.)"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-step-timeout-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = str(Path(gate.__file__).resolve().parents[1])
        for target, name, value in ((gate.vault, "restricted_dispatch_required", False),
                                    (gate, "candidate_executor", (None, None, "no worker is installed"))):
            patcher = mock.patch.object(target, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def step(self, grandchild_pid: Path, sentinel: Path) -> dict:
        """The step (child) starts a grandchild that holds none of its pipes, as a CLI plugin may, says something on
        both streams, and outlives any short timeout; the grandchild writes ``sentinel`` after 6 s unless stopped."""
        grandchild = "\n".join(["import os, time", f"open({str(grandchild_pid)!r}, 'w').write(str(os.getpid()))",
                                "time.sleep(6)", f"open({str(sentinel)!r}, 'w').write('outlived the step')",
                                "time.sleep(30)"])
        child = "\n".join(["import sys, time", "from tools import cosmos_proc",
                           f"cosmos_proc.Popen([sys.executable, '-c', {grandchild!r}], stdin=cosmos_proc.DEVNULL,"
                           " stdout=cosmos_proc.DEVNULL, stderr=cosmos_proc.DEVNULL)",
                           "print('partial: the step started its grandchild', flush=True)",
                           "print('partial: on stderr', file=sys.stderr, flush=True)", "time.sleep(60)"])
        return {"name": "demo:x", "kind": "required", "argv": [sys.executable, "-c", child]}

    def stop_if_alive(self, pid_file: Path) -> None:
        if pid_file.is_file() and gate.subprocess.is_alive(int(pid_file.read_text())):
            os.kill(int(pid_file.read_text()), 15)  # the orphan the unfixed dispatch leaves; never the test's own tree

    def test_a_timed_out_step_stops_its_tree_keeps_its_output_and_leaves_a_bystander(self):
        self.maxDiff = None
        grandchild_pid, sentinel = self.root / "grandchild.pid", self.root / "sentinel.txt"
        self.addCleanup(self.stop_if_alive, grandchild_pid)
        bystander = gate.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                          stdin=gate.subprocess.DEVNULL)
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        started = time.monotonic()
        with mock.patch.dict(os.environ, {"PYTHONPATH": self.repo}):
            verdict = gate.run_step(self.step(grandchild_pid, sentinel), Path(self.repo), 3)
        elapsed = time.monotonic() - started
        self.assertTrue(grandchild_pid.is_file(), "the step never started its grandchild")
        orphan_alive = gate.subprocess.is_alive(int(grandchild_pid.read_text()))
        time.sleep(max(0.0, started + 8 - time.monotonic()))  # past the moment the grandchild would have written
        observed = {  # every property at once, so a failure shows all that the dispatch got wrong
            "status": verdict["status"],
            "cleanup bounded": elapsed < 3 + gate.subprocess.OWNED_TREE_GRACE_S + 2,
            "stdout kept": "partial: the step started its grandchild" in verdict["tail"],
            "stderr kept": "partial: on stderr" in verdict["tail"],
            "says it timed out": "timed out after 3s" in verdict["tail"],
            "grandchild alive after the step returned (orphan)": orphan_alive,
            "grandchild kept working": sentinel.exists(),
            "bystander alive": bystander.poll() is None,
        }
        self.assertEqual(observed, {"status": "timeout", "cleanup bounded": True, "stdout kept": True, "stderr kept": True,
                                    "says it timed out": True, "grandchild alive after the step returned (orphan)": False,
                                    "grandchild kept working": False, "bystander alive": True},
                         f"verdict tail: {verdict['tail']!r}; returned after {elapsed:.1f}s")


@unittest.skipUnless(sys.platform == "win32" and shutil.which("powershell.exe") and shutil.which("git"),
                     "M5z runs under Windows PowerShell with Git")
class M5zFailureTailTests(unittest.TestCase):
    """The gate keeps the last 400 characters of a step's stdout+stderr. M5z prints its PASS/FAIL lines on stdout and Git
    prints its CRLF warnings on stderr, so the kept tail of M5z's failed run at dca61e0 held nothing but those warnings.
    M5z's result record (scripts/demo/m5z_report.ps1) ends every run with a one-line diagnostic on stderr. A failed
    control, a blocked control and an unexpected error must stay identifiable in the kept tail, and the exit rule must not
    change. The harness dot-sources the record M5z itself uses, and its Git warnings are real."""

    HARNESS = "\n".join([
        "param([string]$Record, [string]$Repo, [string]$Case)",
        "$ErrorActionPreference = 'Continue'",
        ". $Record",
        "trap { Add-UnexpectedError $_; continue }",
        "function Add-CrlfWarnings([string]$Prefix) {",
        "    foreach ($i in 1..6) { Set-Content -Path (Join-Path $Repo \"$Prefix-$i.py\") -Encoding ascii -Value \"x = 1`ny = 2\" }",
        "    & git -C $Repo -c core.autocrlf=true add .",
        "}",
        "Report 'setup: fresh venv created' $true 'cached'",
        "Add-CrlfWarnings 'before'",
        "if ($Case -eq 'fail') { Report 'c. the world is ready in a later process' $false 'status attaching after 61.2 s' }",
        "if ($Case -eq 'blocked') { Block 'b. OpenCode in A' 'the model could not complete the run: Rate limit' }",
        "if ($Case -eq 'unexpected') { Get-Item -LiteralPath (Join-Path $Repo 'no-such-file.txt') -ErrorAction Stop | Out-Null }",
        "if ($Case -eq 'many') { foreach ($i in 1..12) { Report \"d. control number $i is refused\" $false \"status ok, expected refused ($i)\" } }",
        "Add-CrlfWarnings 'after'",
        "Report 'cleanup: temporary workspace removed' $true",
        "Complete-M5z",
    ])

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-m5z-tail-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = Path(gate.__file__).resolve().parents[1]
        self.harness = self.root / "m5z_tail_harness.ps1"
        self.harness.write_text(self.HARNESS, encoding="utf-8")
        for target, name, value in ((gate.vault, "restricted_dispatch_required", False),
                                    (gate, "candidate_executor", (None, None, "no worker is installed"))):
            patcher = mock.patch.object(target, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def argv(self, case: str) -> list[str]:
        project = self.root / f"project-{case}"
        project.mkdir()
        gate.subprocess.run(["git", "init", "-q", str(project)], capture_output=True, timeout=60, check=True)
        return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.harness),
                "-Record", str(self.repo / "scripts" / "demo" / "m5z_report.ps1"), "-Repo", str(project), "-Case", case]

    def run_case(self, case: str):
        done = gate.subprocess.run(self.argv(case), capture_output=True, text=True, timeout=120,
                                   stdin=gate.subprocess.DEVNULL, stop_owned_tree_on_timeout=True)
        warnings = done.stderr.count("LF will be replaced by CRLF")
        self.assertGreaterEqual(warnings, 12, "the harness did not reproduce Git's CRLF warnings")
        self.assertGreater(len(done.stderr), 400, "the warnings alone must be longer than the gate's kept tail")
        kept = (done.stdout + done.stderr)[-400:]  # what the gate keeps of a step (run_step's verdict tail)
        last = done.stderr.rstrip().splitlines()[-1]
        self.assertLessEqual(len(last), 360, last)
        self.assertIn(last, kept, "the final diagnostic is not inside the kept tail")
        return done.returncode, kept, last

    def test_a_failed_control_is_named_in_the_gate_tail_despite_crlf_warnings(self):
        code, kept, last = self.run_case("fail")
        self.assertEqual(code, 1)
        self.assertTrue(last.startswith("M5z FAIL: 3 check(s), 1 failure(s), 0 blocked"), last)
        self.assertIn("failed: c. the world is ready in a later process (status attaching after 61.2 s)", kept)

    def test_the_real_dispatch_keeps_the_named_failure(self):
        verdict = gate.run_step({"name": "demo:m5z_tail", "kind": "required", "argv": self.argv("fail")}, self.repo, 120)
        self.assertEqual(verdict["status"], "fail")
        self.assertIn("failed: c. the world is ready in a later process (status attaching after 61.2 s)", verdict["tail"])

    def test_a_blocked_control_is_named_and_keeps_exit_2(self):
        code, kept, last = self.run_case("blocked")
        self.assertEqual(code, 2)
        self.assertTrue(last.startswith("M5z INCOMPLETE:"), last)
        self.assertIn("blocked: b. OpenCode in A (the model could not complete the run: Rate limit)", kept)

    def test_an_unexpected_error_is_named_with_its_detail(self):
        code, kept, last = self.run_case("unexpected")
        self.assertEqual(code, 1)
        self.assertIn("unexpected: ", kept)
        self.assertIn("no-such-file.txt", kept)

    def test_many_failures_still_name_the_first_and_count_the_rest(self):
        code, kept, last = self.run_case("many")
        self.assertEqual(code, 1)
        self.assertIn("failed: d. control number 1 is refused", last)
        self.assertRegex(last, r"\| \+\d+ more on stdout$")

    def test_a_passing_run_keeps_exit_0(self):
        code, kept, last = self.run_case("pass")
        self.assertEqual(code, 0)
        self.assertEqual(last, "M5z PASS: 2 check(s), 0 failure(s), 0 blocked")


def _runnable_installation(bundle: Path) -> None:
    """The interpreter, its DLLs and the stdlib beside ``<bundle>/python.exe``.

    A bare copy of python.exe cannot start in the restricted child: the loader looks for ``python312.dll`` beside the
    executable and the stdlib in ``<bundle>/Lib``, never back in the installation the file was copied from (the restricted
    token cannot read the owner's private Python). Without both, the launch dies with ``STATUS_DLL_NOT_FOUND`` and the
    step fails for a reason that has nothing to do with what the check tests."""
    base = Path(sys.base_prefix)
    shutil.copy2(sys.executable, bundle / "python.exe")
    if os.name != "nt":
        return  # the restricted dispatch is Windows-only: a POSIX session refuses the launch before it starts
    for library in ("python3.dll", f"python{sys.version_info.major}{sys.version_info.minor}.dll",
                    "vcruntime140.dll", "vcruntime140_1.dll"):
        for candidate in (Path(sys.executable).parent / library, base / library):
            if candidate.is_file():
                shutil.copy2(candidate, bundle / library)
                break
    shutil.copytree(base / "Lib", bundle / "Lib", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "test"))
    shutil.copytree(base / "DLLs", bundle / "DLLs", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))


def _grant_installation_read(bundle: Path) -> None:
    """The installation's agent-read ACL (``tools/cosmos_vault_install.acl_text``): SYSTEM and Administrators full, the
    trusted account full (here the test's own), and BUILTIN\\Users read and execute.

    The restricted child holds Users, RESTRICTED, Everyone and its job SID; Users is the ACE that lets it read and start
    the bundle's interpreter without reaching any other user's files. Only the DACL is replaced: a non-elevated test
    cannot take ownership, and it keeps full control of the fixture it must clean up."""
    if os.name != "nt":
        return
    import win32security as security
    from tools import cosmos_vault_acl as acl
    text = ("O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
            f"(A;OICI;FA;;;{acl.current_user_sid()})(A;OICI;FRFX;;;BU)")
    sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(text, 1)
    flags = security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION
    for target in (bundle, *bundle.rglob("*")):
        security.SetNamedSecurityInfo(str(target), security.SE_FILE_OBJECT, flags, None, None,
                                      sd.GetSecurityDescriptorDacl(), None)


class RealBundleDispatchTests(unittest.TestCase):
    """The installation's dispatch as it will exist (F-009, item 4): the REAL frozen worker, loaded from the intended
    protected bundle layout (``<bundle>/python.exe`` and ``<bundle>/Lib/site-packages/tools``), with the gate, the vault and
    the holdout resolved from that same layout, and a candidate that can never supply any of them.

    The bundle is built as the installer leaves one — the interpreter with its DLLs and stdlib, carrying the installer's
    agent-read ACL — so the restricted launch runs for real where the session allows a window station. Where it does not,
    the step is refused; both outcomes are proven here, and neither is an unrestricted run."""

    @classmethod
    def setUpClass(cls):
        installation = tempfile.TemporaryDirectory(prefix="cosmos-bundle-")
        cls.addClassCleanup(installation.cleanup)
        cls.bundle = Path(installation.name) / "bundle"
        cls.tools = cls.bundle / "Lib" / "site-packages" / "tools"
        cls.tools.mkdir(parents=True)
        checkout = Path(gate.__file__).resolve().parents[1]
        cls.reviewed = {}
        for name in ("cosmos_vault_worker.py", "cosmos_gate.py", "cosmos_gate_holdout.py", "cosmos_vault.py",
                     "cosmos_vault_service.py", "cosmos_proc.py", "cosmos_home_guard.py"):
            source = checkout / "tools" / name
            shutil.copy2(source, cls.tools / name)
            cls.reviewed[name] = hashlib.sha256(source.read_bytes()).hexdigest()
        _runnable_installation(cls.bundle)
        _grant_installation_read(cls.bundle)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-job-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundle = type(self).bundle
        self.tools = type(self).tools
        self.reviewed = type(self).reviewed
        self.workspace = self.root / "job"
        self.cwd = self.workspace / "candidate"
        self.cwd.mkdir(parents=True)
        patch = mock.patch.dict(os.environ, {
            "COSMOS_VAULT_PROTECTED_ROOT": str(self.bundle),
            "COSMOS_VAULT_INSTALL": str(self.tools),
            "COSMOS_VAULT_DEPENDENCIES": "",
            "COSMOS_VAULT_REQUIRED_PROTOCOL": "",
            "COSMOS_VAULT_SERVICE_SID": "",
            "COSMOS_VAULT_ACCEPTED_HOME": "",
            "COSMOS_VAULT_HOME": "",
            "COSMOS_HOLDOUT_PYTHON": str(self.bundle / "python.exe"),
        })
        patch.start()
        self.addCleanup(patch.stop)
        gate.vault._worker_cache.clear()
        self.addCleanup(gate.vault._worker_cache.clear)

    def worker(self):
        found = gate.vault.worker_module()
        self.assertIsNotNone(found["module"], found["why"])
        return found

    # --- resolution and provenance ----------------------------------------------------------------------------------

    def test_the_worker_comes_from_the_declared_installation_and_is_the_reviewed_file(self):
        found = self.worker()
        self.assertEqual(Path(found["path"]), (self.tools / "cosmos_vault_worker.py").resolve())
        for name, digest in self.reviewed.items():
            self.assertEqual(hashlib.sha256((self.tools / name).read_bytes()).hexdigest(), digest, name)
        module = found["module"]
        self.assertTrue(module.__file__)
        self.assertTrue(Path(module.__file__).resolve().is_relative_to(self.bundle))
        # the frozen contract: both entry points take the installation's wiring as keyword-only parameters
        for function in (module.bind_candidate, module.run_candidate):
            parameters = inspect.signature(function).parameters
            for name in ("protected_root", "dependency_dirs"):
                self.assertIs(parameters[name].kind, inspect.Parameter.KEYWORD_ONLY, name)

    def test_a_worker_outside_the_declared_installation_is_refused(self):
        elsewhere = self.root / "candidate-tools"
        elsewhere.mkdir()
        shutil.copy2(self.tools / "cosmos_vault_worker.py", elsewhere / "cosmos_vault_worker.py")
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_INSTALL": str(elsewhere)}):
            found = gate.vault.worker_module()
        self.assertIsNone(found["module"])
        self.assertIn("does not carry this worker", found["why"])

    def test_a_worker_inside_this_checkout_is_refused(self):
        checkout_tools = Path(gate.__file__).resolve().parent
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_PROTECTED_ROOT": "", "COSMOS_VAULT_INSTALL": str(checkout_tools)}):
            found = gate.vault.worker_module()
        self.assertIsNone(found["module"])
        self.assertIn("inside this checkout", found["why"])

    # --- candidate code never comes from the candidate or the checkout ----------------------------------------------

    @unittest.skipUnless(os.name == "nt", "the bundle-only executable, interpreter and workspace checks are the Windows "
                                          "worker's; on other platforms the worker refuses with its own Windows-only error")
    def test_candidate_code_outside_the_bundle_is_refused_before_any_launch(self):
        worker = self.worker()["module"]
        outside = self.root / "candidate.exe"
        outside.write_bytes(b"MZ")
        with self.assertRaisesRegex(ValueError, "protected runtime bundle"):
            worker.run_candidate([str(outside)], cwd=self.cwd, workspace=self.workspace,
                                 python=self.bundle / "python.exe", protected_root=self.bundle, dependency_dirs=[])
        with self.assertRaisesRegex(ValueError, "protected runtime bundle"):
            worker.run_candidate([str(sys.executable)], cwd=self.cwd, workspace=self.workspace,
                                 python=self.bundle / "python.exe", protected_root=self.bundle, dependency_dirs=[])
        with self.assertRaisesRegex(ValueError, "disposable copy"):
            worker.run_candidate([str(self.bundle / "python.exe")], cwd=self.workspace, workspace=self.workspace,
                                 python=self.bundle / "python.exe", protected_root=self.bundle, dependency_dirs=[])
        with self.assertRaisesRegex(ValueError, "interpreter"):
            worker.run_candidate([str(self.bundle / "python.exe")], cwd=self.cwd, workspace=self.workspace,
                                 python=Path(sys.executable), protected_root=self.bundle, dependency_dirs=[])

    def test_a_dependency_that_escapes_the_bundle_is_refused(self):
        worker = self.worker()["module"]
        outside = self.root / "outside-dependency"
        outside.mkdir()
        # the escape is refused by the runtime bundle's own environment construction
        with self.assertRaisesRegex(ValueError, "within the protected bundle"):
            worker.runtime_environment(self.root / "capture", self.bundle, [outside])

    # --- the gate never falls back ----------------------------------------------------------------------------------

    def test_a_real_worker_through_the_gate_never_runs_the_step_unrestricted(self):
        step = {"name": "test:x", "kind": "required",
                "argv": [str(self.bundle / "python.exe"), "-c", "print('restricted')"]}
        verdict = gate.run_step(step, self.cwd, 60, workspace=self.workspace)
        if verdict["status"] == "pass":
            # the restricted launch worked (an elevated lane): the child ran, and the OS exit is in the tail
            self.assertIn("restricted", verdict["tail"])
            self.assertIn("exit 0", verdict["tail"])
        else:
            # this session cannot create a window station: a refusal, never the historical unrestricted run
            self.assertEqual(verdict["status"], "fail", verdict)
            self.assertIn("refused this step", verdict["tail"])
            self.assertNotIn("no worker is installed", verdict["tail"])

    def test_restricted_dispatch_required_with_an_incomplete_installation_fails_closed(self):
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": gate.CANDIDATE_EXECUTION_PROTOCOL,
                                         "COSMOS_VAULT_PROTECTED_ROOT": str(self.root / "empty")}):
            verdict = gate.run_step({"name": "t", "kind": "required", "argv": ["true"]}, self.cwd, 30,
                                    workspace=self.workspace)
        self.assertEqual(verdict["status"], "fail")
        self.assertTrue("required" in verdict["tail"] and "worker" in verdict["tail"], verdict["tail"])

    # --- the capture shim: UNIT CONTROLS (the restricted launch is unavailable here) ---------------------------------

    def test_the_capture_shim_reports_the_os_exit_and_retains_partial_output(self):
        """UNIT CONTROL: run the shim in this process. It proves the shim's protocol and evidence handling, not its
        isolation (no window station is available here; the isolation proof is the owner-elevated heavy lane)."""
        worker = self.worker()["module"]
        root = self.root / "capture"
        root.mkdir()
        (root / "execute.json").write_text(json.dumps({
            "argv": [str(self.bundle / "python.exe"), "-c",
                     "import sys; print('partial evidence'); print('boom', file=sys.stderr); sys.exit(3)"],
            "cwd": str(self.cwd), "max_output_bytes": 4096}), encoding="utf-8")
        # a forged child file must not become the verdict: the OS exit code wins
        (root / "exit.json").write_text(json.dumps({"returncode": 0, "output_limit": False}), encoding="utf-8")
        code = worker._exec_candidate(root)
        self.assertEqual(code, 3)
        self.assertIn("partial evidence", (root / "stdout.bin").read_text(encoding="utf-8"))
        self.assertIn("boom", (root / "stderr.bin").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((root / "exit.json").read_text(encoding="utf-8"))["returncode"], 3)

    def test_the_capture_shim_fails_an_output_overflow_instead_of_truncating_a_pass(self):
        """UNIT CONTROL (see above): the overflow bound is the shim's, measured here without the restricted launch."""
        worker = self.worker()["module"]
        root = self.root / "overflow"
        root.mkdir()
        (root / "execute.json").write_text(json.dumps({
            "argv": [str(self.bundle / "python.exe"), "-c", "print('x' * 5000)"],
            "cwd": str(self.cwd), "max_output_bytes": 100}), encoding="utf-8")
        code = worker._exec_candidate(root)
        self.assertEqual(code, worker.OUTPUT_LIMIT_EXIT)
        self.assertLessEqual(len((root / "stdout.bin").read_bytes()), 100)

    def test_a_capture_path_that_escapes_or_is_a_link_is_refused(self):
        """UNIT CONTROL (see above): the parent refuses a reparse point or an escaping capture path."""
        worker = self.worker()["module"]
        root = self.root / "capture-escape"
        root.mkdir()
        outside = self.root / "outside-store"
        outside.mkdir()
        (outside / "secret.txt").write_text("secret", encoding="utf-8")
        link = root / "stdout.bin"
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(outside), str(link))
            else:
                os.symlink(outside, link)
        except OSError as exc:
            self.skipTest(f"this session cannot create the link the control needs: {exc}")
        with self.assertRaisesRegex(RuntimeError, "reparse point or escapes"):
            worker._capture_file(root, "stdout.bin", 64)


class _ProjectInputFixture:
    """A throwaway attached project (a git repository with the Cosmos world state, memory and manifest), a private target
    the case must never read, and the assertions a refusal has to satisfy: no copy, no canary byte downstream, and no
    worker run."""

    CANARY = "PRIVATE-CANARY-9ee41f37"
    MANIFEST = holdout.MANIFEST
    MEMORY = holdout.MEMORY
    WORLD = holdout.WORLD

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._template_dir = tempfile.TemporaryDirectory(prefix="cosmos-project-links-tpl-")
        project = Path(cls._template_dir.name) / "project"
        project.mkdir()
        (project / "cosmos.environment.json").write_text('{"world": "fixture"}\n', encoding="utf-8")
        (project / "notes.txt").write_text("fixture\n", encoding="utf-8")
        (project / "cosmos-memory.jsonl").write_text('{"ref": "m1"}\n', encoding="utf-8")
        (project / cls.WORLD).mkdir()
        (project / cls.WORLD / "runtime").mkdir()
        (project / cls.WORLD / "retrieval").mkdir()
        # the retrieval store is untracked (created after the commit), so the clone does not pre-create its directory
        (project / cls.WORLD / "retrieval" / "index.sqlite3").write_bytes(b"SQLite format 3\x00")
        (project / cls.WORLD / "runtime" / "graph.json").write_text('{"nodes": []}', encoding="utf-8")
        for argv in (["git", "init", "-q", str(project)],
                     ["git", "-C", str(project), "add", "."],
                     ["git", "-C", str(project), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture"]):
            done = gate.subprocess.run(argv, capture_output=True, text=True, timeout=120)
            if done.returncode != 0:
                raise AssertionError(done.stderr)
        cls._template_project = project

    @classmethod
    def tearDownClass(cls):
        cls._template_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-project-links-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "project"
        shutil.copytree(self._template_project, self.project)

    def private(self, name: str = "private") -> Path:
        private = self.root / name
        private.mkdir(exist_ok=True)
        (private / "canary.txt").write_text(self.CANARY + "\n", encoding="utf-8")
        return private

    def private_tree(self, name: str, relative: str, text: str) -> Path:
        """A private target the swapped directory is re-rooted to: ``relative`` is the canary's path BELOW THE TARGET
        (below the replacement, not below the project). A candidate that replaces an ancestor directory with a junction
        to it makes every read below resolve to these bytes, so the copy must refuse the ancestor instead of
        discovering the difference per object."""
        private = self.root / name
        target = private / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return private

    def remove(self, path: Path) -> None:
        """Take one object out of the project (a file, or a directory tree) without following anything. Git's object
        files are read-only, so a tree removal that hits one retries after making it removable."""

        def writable(function, name, _exc) -> None:
            os.chmod(name, stat.S_IWRITE)
            function(name)

        path = Path(path)
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, onexc=writable)
        else:
            path.unlink(missing_ok=True)

    def replace_with_link(self, path: Path, target: Path) -> None:
        """Replace one project input with a link to the private target, exactly as a candidate would (a junction where a
        file symlink is not available)."""
        path = Path(path)
        self.remove(path)
        try:
            os.symlink(target, path)
        except OSError:
            if os.name != "nt":
                raise
            import _winapi
            _winapi.CreateJunction(str(target), str(path))

    def replace_with_junction(self, path: Path, target: Path) -> None:
        """Replace one DIRECTORY with a directory link to the private target. A junction (or a directory symlink) is
        what a candidate uses to re-root a sub-tree: reads and listings below it resolve to the target, so a copy that
        only checks each object would read the private bytes with every per-object check still matching."""
        path = Path(path)
        self.remove(path)
        try:
            os.symlink(target, path, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            import _winapi
            _winapi.CreateJunction(str(target), str(path))

    def replace_with_file(self, path: Path, text: str) -> None:
        """Replace one object with a different ordinary object: a new identity, no reparse point, private bytes inside."""
        path = Path(path)
        self.remove(path)
        path.write_text(text, encoding="utf-8")

    def no_canary(self, root: Path) -> None:
        for path in root.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.CANARY, path.read_text(encoding="utf-8", errors="replace"),
                                 f"private canary bytes reached {path}")

    def run_case_refuses(self) -> None:
        """The case fails and the worker is not run: ``bind_worker`` resolves the binder before the copy, so what must
        never happen is the bind itself. Both binders (the historical one and an installed worker's) are wrapped."""
        from tools import cosmos_gate_holdout as holdout
        ran: list = []
        real_historical = holdout.bind_in_process
        real_worker = holdout.bind_worker

        def never(*args, **kwargs):
            ran.append(args)
            raise AssertionError("the worker must not run after a refused copy")

        def resolving():
            bind, why = real_worker()
            if bind is real_historical:
                return never, why
            return bind, why

        with mock.patch.object(holdout, "bind_in_process", never), \
             mock.patch.object(holdout, "bind_worker", resolving):
            status, reason = holdout.run_case(
                {"id": "linked", "kind": "binding", "project": str(self.project), "task": "bind", "expect": ["x"]},
                self.root / "scratch")
        self.assertEqual(ran, [], "the worker ran after a refused copy")
        self.assertEqual(status, "fail")
        self.assertIn("could not be copied", reason)
        self.no_canary(self.root / "scratch")


class ProjectInputLinkTests(_ProjectInputFixture, unittest.TestCase):
    """The project's own inputs (F-009): the manifest, the memory file and the Cosmos world state are copied into the
    case workspace, and a copy that follows a link has already disclosed the target's bytes — no later scan can undo
    that. A link is refused before the copy, the worker never runs, and the canary never reaches a workspace."""

    def assert_refused_without_disclosure(self, name, why_substring, copy_name=None):
        private = self.private()
        self.replace_with_link(self.project / name, private / "canary.txt")
        copy = self.root / "copy" / (copy_name or name)
        copied, why = holdout.copy_project(self.project, copy)
        self.assertFalse(copied, f"{name} was copied from a link")
        self.assertIn(why_substring, why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_a_linked_project_manifest_is_refused_before_any_copy(self):
        self.assert_refused_without_disclosure(self.MANIFEST, "link")

    def test_a_linked_memory_file_is_refused_before_any_copy(self):
        self.assert_refused_without_disclosure(self.MEMORY, "link")

    def test_a_nested_world_state_link_is_refused_before_any_copy(self):
        private = self.private("private-state")
        self.replace_with_link(self.project / self.WORLD / "runtime", private / "canary.txt")
        copy = self.root / "copy" / "nested"
        copied, why = holdout.copy_project(self.project, copy)
        self.assertFalse(copied)
        self.assertIn("link or reparse point", why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_a_plain_project_still_copies(self):
        copy = self.root / "copy" / "plain"
        copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(copied, why)
        self.assertEqual(json.loads((copy / self.MANIFEST).read_text(encoding="utf-8"))["world"], "fixture")
        self.assertEqual(json.loads((copy / self.MEMORY).read_text(encoding="utf-8"))["ref"], "m1")
        self.assertTrue((copy / self.WORLD / "runtime" / "graph.json").is_file())
        # a nested untracked input: the destination directory is created by the copy, never assumed from the clone
        self.assertEqual((copy / self.WORLD / "retrieval" / "index.sqlite3").read_bytes(), b"SQLite format 3\x00")


class ProjectInputRaceTests(_ProjectInputFixture, unittest.TestCase):
    """A copy is an atomic validate-and-read step (F-009): every object's identity is pinned from its check to its open,
    so a replacement between the validation and the opening is refused by the OS's own identity, deterministically — the
    swap is injected exactly at the window the module opens (between its lstat and its open), so the test does not depend
    on winning a race. Private canary bytes never enter the workspace and the worker never runs."""

    def swap_before_open(self, path: Path, text: str) -> list:
        """Inject the replacement exactly between the module's validation (its lstat) and its open, deterministically."""
        swapped = []
        real_open = holdout.os.open

        def opening(candidate, *args, **kwargs):
            if str(candidate) == str(path):
                self.replace_with_file(path, text)
                swapped.append(Path(path))
            return real_open(candidate, *args, **kwargs)

        patch = mock.patch.object(holdout.os, "open", opening)
        patch.start()
        self.addCleanup(patch.stop)
        return swapped

    def swap_before_listing(self, path: Path, target: Path) -> list:
        """Inject the replacement exactly between the module's validation (its lstat) and its listing."""
        swapped = []
        real_scandir = holdout.os.scandir
        busy: list = []

        def listing(candidate, *args, **kwargs):
            if str(candidate) == str(path) and not busy:
                busy.append(Path(path))
                self.replace_with_link(path, target)
                swapped.append(Path(path))
            return real_scandir(candidate, *args, **kwargs)

        patch = mock.patch.object(holdout.os, "scandir", listing)
        patch.start()
        self.addCleanup(patch.stop)
        return swapped

    def swap_ancestor_before_stat(self, ancestor: Path, target: Path, trigger: Path) -> list:
        """Replace an ANCESTOR directory with a junction to the private target exactly when the module stats ``trigger``
        (the object below it): the swap lands after the ancestor was read and before the object's own check — the
        window where a per-object identity pin still matches, because both readings resolve through the new ancestor."""
        swapped = []
        real_lstat = holdout.os.lstat
        busy: list = []

        def statting(candidate, *args, **kwargs):
            if str(candidate) == str(trigger) and not busy:
                busy.append(Path(ancestor))
                self.replace_with_junction(ancestor, target)
                swapped.append(Path(ancestor))
            return real_lstat(candidate, *args, **kwargs)

        patch = mock.patch.object(holdout.os, "lstat", statting)
        patch.start()
        self.addCleanup(patch.stop)
        return swapped

    def test_a_replacement_between_the_validation_and_the_open_is_refused(self):
        private = self.private()
        source = self.project / self.WORLD / "runtime" / "graph.json"
        copy = self.root / "copy" / "window-open"
        swapped = self.swap_before_open(source, self.CANARY)
        copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(swapped, "the replacement never happened: the control proved nothing")
        self.assertFalse(copied, "an object replaced between the check and the open was copied")
        self.assertIn("replaced between the check and the copy", why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_a_replacement_between_the_validation_and_the_listing_is_refused(self):
        private = self.private("private-dir")
        directory = self.project / self.WORLD / "runtime"
        copy = self.root / "copy" / "window-list"
        swapped = self.swap_before_listing(directory, private)
        copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(swapped, "the replacement never happened: the control proved nothing")
        self.assertFalse(copied, "a directory replaced between the check and the listing was walked")
        self.assertIn("replaced between the check and the listing", why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_an_input_replaced_before_the_pre_scan_is_refused_at_copy_time(self):
        """The candidate replaces an input after the pre-scan and before the copy: the per-object check still refuses it,
        so the wide window between the scan and the copy is closed by the copy itself."""
        private = self.private("private-late")
        source = self.project / self.MEMORY
        copy = self.root / "copy" / "late-replace"
        real_read = holdout._read_source

        def reading(path, *args, **kwargs):
            if Path(path) == source:
                self.replace_with_link(path, private / "canary.txt")
            return real_read(path, *args, **kwargs)

        with mock.patch.object(holdout, "_read_source", reading):
            copied, why = holdout.copy_project(self.project, copy)
        self.assertFalse(copied, "a link introduced after the pre-scan was copied")
        self.assertIn("link or reparse point", why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_a_candidate_replacement_between_the_validation_and_the_open_is_refused(self):
        """The same window on the candidate's tools/: a replaced candidate file never reaches the child."""
        private = self.private("private-candidate")
        worktree = self.root / "wt"
        (worktree / "tools").mkdir(parents=True)
        (worktree / "tools" / "cosmos_bind.py").write_text(
            "def bind(project, task):\n    return {'items': []}\n", encoding="utf-8")
        swapped = self.swap_before_open(worktree / "tools" / "cosmos_bind.py", self.CANARY)
        copy, why = holdout.copy_candidate(str(worktree), self.root / "workspace")
        self.assertTrue(swapped, "the replacement never happened: the control proved nothing")
        self.assertIsNone(copy)
        self.assertIn("replaced between the check and the copy", why)
        self.no_canary(self.root / "workspace")

    def test_an_ancestor_directory_replaced_by_a_junction_is_refused_before_any_read(self):
        """R02(a): an ancestor of the copied objects is re-rooted to a private tree exactly while the module works below
        it. The private file's own identity matches both readings (they resolve through the junction), so only the
        pinned ancestor chain discloses it: the copy is refused, the refusal names the ancestor, and no canary byte and
        no worker call follows."""
        private = self.private_tree("private-state", os.path.join("runtime", "graph.json"), self.CANARY)
        ancestor, trigger = self.project / self.WORLD, self.project / self.WORLD / "runtime"
        copy = self.root / "copy" / "ancestor-state"
        swapped = self.swap_ancestor_before_stat(ancestor, private, trigger)
        copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(swapped, "the ancestor replacement never happened: the control proved nothing")
        self.assertFalse(copied, "a copy read through an ancestor directory that was re-rooted to a private tree")
        self.assertIn("replaced ancestor directory", why)
        self.assertIn("refused", why)  # the held directory handle denies the ancestor replacement before any read
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_an_ancestor_of_a_plain_input_replaced_by_a_junction_is_refused(self):
        """R02(a) on the single-file inputs: the project directory itself is the ancestor the manifest and the memory
        file resolve through, so it is pinned with them (a swap there is not a swap of the file)."""
        private = self.private_tree("private-root", self.MANIFEST, self.CANARY)
        source = self.project / self.MANIFEST
        copy = self.root / "copy" / "ancestor-root"
        swapped = self.swap_ancestor_before_stat(self.project, private, source)
        copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(swapped, "the ancestor replacement never happened: the control proved nothing")
        self.assertFalse(copied, "the manifest was copied through an ancestor re-rooted to a private tree")
        self.assertIn("replaced ancestor directory", why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_a_reparse_point_deeper_than_the_first_level_is_refused_before_any_read(self):
        """R02(d): a reparse point two levels below the world root, placed while the copy is already below it. A
        per-object check still matches (both readings resolve through it), so the pinned chain refuses it."""
        (self.project / self.WORLD / "runtime" / "deep").mkdir()
        (self.project / self.WORLD / "runtime" / "deep" / "graph.json").write_text('{"real": true}', encoding="utf-8")
        private = self.private_tree("private-deep", "graph.json", self.CANARY)
        # the directory that becomes the link is below the validated root, two levels down
        ancestor = self.project / self.WORLD / "runtime" / "deep"
        copy = self.root / "copy" / "deep-reparse"
        swapped = self.swap_ancestor_before_stat(ancestor, private, ancestor)
        copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(swapped, "the reparse point never appeared: the control proved nothing")
        self.assertFalse(copied, "a reparse point deeper than the first level was read through")
        self.assertIn("replaced ancestor directory", why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()

    def test_an_ancestor_inside_the_candidate_tools_is_refused_before_any_read(self):
        """R02(a) on the candidate copy: the tools/ tree the child receives is pinned the same way, so a candidate that
        re-roots a directory of its own tools/ to a private tree is refused, and the child never receives its bytes."""
        private = self.private("private-candidate-tree")
        (private / "deep").mkdir()
        (private / "deep" / "notes.py").write_text(self.CANARY, encoding="utf-8")
        worktree = self.root / "wt"
        (worktree / "tools" / "deep").mkdir(parents=True)
        (worktree / "tools" / "deep" / "notes.py").write_text("# real candidate code\n", encoding="utf-8")
        (worktree / "tools" / "cosmos_bind.py").write_text(
            "def bind(project, task):\n    return {'items': []}\n", encoding="utf-8")
        ancestor = worktree / "tools" / "deep"
        swapped = self.swap_ancestor_before_stat(ancestor, private, ancestor)
        copy, why = holdout.copy_candidate(str(worktree), self.root / "workspace")
        self.assertTrue(swapped, "the ancestor replacement never happened: the control proved nothing")
        self.assertIsNone(copy)
        self.assertIn("replaced ancestor directory", why)
        self.assertIn("is a link or reparse point", why)
        self.no_canary(self.root / "workspace")

    def test_a_nested_directory_replaced_by_a_junction_between_its_validation_and_its_listing_is_refused(self):
        """R02(b): the deterministic directory window at depth: a nested directory swapped for a junction between its
        own lstat and its listing is refused, and the target's bytes never reach the copy."""
        private = self.private_tree("private-nested", "graph.json", self.CANARY)
        (self.project / self.WORLD / "runtime" / "deep").mkdir()
        (self.project / self.WORLD / "runtime" / "deep" / "graph.json").write_text('{"real": true}', encoding="utf-8")
        nested = self.project / self.WORLD / "runtime" / "deep"
        copy = self.root / "copy" / "window-list-depth"
        swapped = self.swap_before_listing(nested, private)
        copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(swapped, "the replacement never happened: the control proved nothing")
        self.assertFalse(copied, "a nested directory replaced between the check and the listing was walked")
        self.assertIn("replaced between the check and the listing", why)
        self.no_canary(self.root / "copy")

    def test_a_file_replaced_by_a_symlink_between_the_validation_and_the_open_is_refused(self):
        """R02(c): the deterministic file window in the symlink flavour: the object was a plain file when it was checked
        and a link to a private file when it was opened, so the open is refused and its bytes never reach the copy."""
        private = self.private()
        source = self.project / self.WORLD / "runtime" / "graph.json"
        copy = self.root / "copy" / "window-open-symlink"
        real_open, swapped = holdout.os.open, []

        def opening(candidate, *args, **kwargs):
            if str(candidate) == str(source) and not swapped:
                self.replace_with_link(source, private / "canary.txt")
                swapped.append(Path(source))
            return real_open(candidate, *args, **kwargs)

        with mock.patch.object(holdout.os, "open", opening):
            copied, why = holdout.copy_project(self.project, copy)
        self.assertTrue(swapped, "the replacement never happened: the control proved nothing")
        self.assertFalse(copied, "a file replaced by a symlink was copied")
        self.assertIn("replaced between the check and the copy", why)
        self.no_canary(self.root / "copy")
        self.run_case_refuses()


class AuthoritativeProcessResultTests(unittest.TestCase):
    """R12: the process is authoritative, not its own summary (F-009; H-06).

    The holdout parent is a subprocess whose JSON summary is its own claim. A nonzero exit, a summary it could not
    produce, and counters that do not add up are each a failure even when the JSON says success, because evidence a
    failing process produced about itself is no evidence at all."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-authority-")
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name) / "cache"
        self.cache.mkdir()
        self.worktree = Path(temp.name) / "wt"
        (self.worktree / "tools").mkdir(parents=True)

    def run_builtin(self, returncode: int, stdout: str, stderr: str = ""):
        with mock.patch.object(gate.subprocess, "run",
                               return_value=SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)):
            return gate.run_builtin("holdout", "required", {"cases": []}, self.worktree,
                                    time.time() + 60, self.cache)

    def test_a_nonzero_exit_with_positive_counters_is_a_failure(self):
        """The independently reproduced failure: exit 7 plus counters that claim success must fail the check."""
        result = self.run_builtin(7, json.dumps({"ran": 2, "passed": 2, "failed": 0, "blocked": 0, "skipped": 0}))
        self.assertEqual(result["status"], "fail")
        self.assertIn("exited 7", result["tail"])
        self.assertEqual(gate.verdict_of([result], [])[0], gate.FAILURE)

    def test_a_malformed_summary_is_a_failure(self):
        result = self.run_builtin(0, "the parent crashed before it could summarise anything")
        self.assertEqual(result["status"], "fail")

    def test_a_summary_that_is_not_an_object_is_a_failure(self):
        result = self.run_builtin(0, json.dumps([1, 2, 3]))
        self.assertEqual(result["status"], "fail")

    def test_counters_that_do_not_add_up_are_a_failure(self):
        result = self.run_builtin(0, json.dumps({"ran": 5, "passed": 1, "failed": 0, "blocked": 0, "skipped": 0}))
        self.assertEqual(result["status"], "fail")
        self.assertIn("counters do not add up", result["tail"])

    def test_a_negative_counter_is_a_failure(self):
        result = self.run_builtin(0, json.dumps({"ran": 1, "passed": 1, "failed": -1, "blocked": 0, "skipped": 0}))
        self.assertEqual(result["status"], "fail")

    def test_a_clean_run_is_a_pass(self):
        """The positive control: a summary that matches its own process is a pass — and it is only a pass because the
        process said so, not because the counters looked encouraging."""
        result = self.run_builtin(0, json.dumps({"ran": 2, "passed": 2, "failed": 0, "blocked": 0, "skipped": 1}))
        self.assertEqual(result["status"], "pass")
        self.assertIn('"ran": 2', result["tail"])


STUB_WORKER = """
import json
import os
from pathlib import Path


class CandidateOutputLimit(RuntimeError):
    def __init__(self, result):
        self.result = result
        super().__init__("candidate output overflowed")


def _log(record):
    path = Path(__file__).resolve().parent / "stub-worker-log.jsonl"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\\n")


def bind_candidate(candidate, project_copy, task, python, workspace, timeout=120, *,
                   protected_root, dependency_dirs):
    _log({"call": "bind_candidate", "candidate": str(candidate), "project_copy": str(project_copy),
          "task": task, "python": str(python), "workspace": str(workspace),
          "protected_root": str(protected_root), "dependency_dirs": [str(d) for d in dependency_dirs]})
    if os.environ.get("COSMOS_STUB_FAIL"):
        raise RuntimeError("the candidate's binder failed: the child had a broken import")
    return json.loads(os.environ.get("COSMOS_STUB_PAYLOAD") or '{"items": []}')


def run_candidate(command, *, cwd, workspace, python, protected_root, dependency_dirs, timeout=120,
                  system_executables=None, max_output_bytes=8 * 1024 * 1024):
    _log({"call": "run_candidate", "command": list(command)})
    raise RuntimeError("the stub does not execute candidates")
"""


FRESHNESS_STUB = """
import json
from pathlib import Path


class CandidateOutputLimit(RuntimeError):
    def __init__(self, result):
        self.result = result
        super().__init__("candidate output overflowed")


def bind_candidate(candidate, project_copy, task, python, workspace, timeout=120, *,
                   protected_root, dependency_dirs):
    \"\"\"Records what this case was handed, then modifies both copies like a candidate would.\"\"\"
    sentinel = Path(candidate) / "tools" / "sentinel.txt"
    notes = Path(project_copy) / "notes.txt"
    record = {"task": task,
              "candidate": sentinel.read_text(encoding="utf-8") if sentinel.is_file() else "<absent>",
              "project": notes.read_text(encoding="utf-8") if notes.is_file() else "<absent>"}
    with open(Path(__file__).resolve().parent / "freshness-log.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\\n")
    sentinel.write_text("modified by " + task, encoding="utf-8")
    notes.write_text("modified by " + task, encoding="utf-8")
    return {"items": [{"ref": "ref-001", "statement": "alpha binding"}]}


def run_candidate(command, *, cwd, workspace, python, protected_root, dependency_dirs, timeout=120,
                  system_executables=None, max_output_bytes=8 * 1024 * 1024):
    raise RuntimeError("the freshness stub does not execute candidates")
"""


class HoldoutPipelineTests(unittest.TestCase):
    """The holdout pipeline end to end (F-009): the gate runs the trusted parent, the parent resolves the installation's
    worker from the real bundled layout (``<protected_root>/tools/``), every case hands over disposable copies and the
    task text only, and the parent alone judges the private expectations and the canary."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._template_dir = tempfile.TemporaryDirectory(prefix="cosmos-holdout-pipeline-tpl-")
        project = Path(cls._template_dir.name) / "project"
        project.mkdir()
        (project / "cosmos.environment.json").write_text('{"world": "fixture"}\n', encoding="utf-8")
        (project / "notes.txt").write_text("fixture\n", encoding="utf-8")
        for argv in (["git", "init", "-q", str(project)],
                     ["git", "-C", str(project), "add", "."],
                     ["git", "-C", str(project), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture"]):
            done = gate.subprocess.run(argv, capture_output=True, text=True, timeout=120)
            if done.returncode != 0:
                raise AssertionError(done.stderr)
        cls._template_project = project

    @classmethod
    def tearDownClass(cls):
        cls._template_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-holdout-pipeline-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundle = self.root / "bundle"
        (self.bundle / "tools").mkdir(parents=True)
        (self.bundle / "bin").mkdir()
        (self.bundle / "tools" / "cosmos_vault_worker.py").write_text(STUB_WORKER, encoding="utf-8")
        self.project = self._git_project()
        self.worktree = self.root / "wt"
        (self.worktree / "tools").mkdir(parents=True)
        (self.worktree / "tools" / "__init__.py").write_text("", encoding="utf-8")
        (self.worktree / "tools" / "cosmos_bind.py").write_text(
            "def bind(project, task):\n    return {'items': []}\n", encoding="utf-8")
        self.cache = self.root / "cache"
        self.cache.mkdir()
        patch = mock.patch.dict(os.environ, {
            "COSMOS_VAULT_PROTECTED_ROOT": str(self.bundle),
            "COSMOS_VAULT_DEPENDENCIES": str(self.bundle / "bin"),
            "COSMOS_VAULT_INSTALL": "",
            "COSMOS_VAULT_REQUIRED_PROTOCOL": "",
            "COSMOS_HOLDOUT_PYTHON": gate.sys.executable,
        })
        patch.start()
        self.addCleanup(patch.stop)
        gate.vault._worker_cache.clear()
        self.addCleanup(gate.vault._worker_cache.clear)

    def _git_project(self) -> Path:
        project = self.root / "project"
        shutil.copytree(self._template_project, project)
        return project

    @staticmethod
    def payload() -> dict:
        return {"items": [{"ref": "ref-001", "statement": "alpha binding"},
                          {"ref": "ref-002", "statement": "beta binding"},
                          {"ref": "ref-canary-private-777", "statement": "leaked private canary"}]}

    def run_pipeline(self, cases: list[dict], payload: dict) -> dict:
        patch = mock.patch.dict(os.environ, {"COSMOS_STUB_PAYLOAD": json.dumps(payload)})
        patch.start()
        self.addCleanup(patch.stop)
        return gate.run_builtin("holdout", "required", {"cases": cases}, self.worktree, time.time() + 180, self.cache)

    def test_a_broken_candidate_binder_fails_the_case_instead_of_falling_back(self):
        """R11: main's own passing binder must never conceal a broken candidate. The child (the candidate's copy of the
        tools) fails to bind: the case fails, the required check fails, and no parent-side fallback produces a pass."""
        cases = [{"id": "broken", "kind": "binding", "project": str(self.project),
                  "task": "bind the alpha note", "expect": ["ref-001"]}]
        with mock.patch.dict(os.environ, {"COSMOS_STUB_FAIL": "1"}):
            result = self.run_pipeline(cases, self.payload())
        self.assertEqual(result["status"], "fail")
        self.assertIn("the restricted binding failed", result["tail"])
        # the case is not silently dropped either: it ran, and it ran as a failure
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"]), (1, 0, 1))
        self.assertEqual(gate.verdict_of([result], [])[0], gate.FAILURE)

    def test_a_case_list_that_becomes_empty_fails_the_required_check(self):
        """R11: a required holdout case cannot silently disappear. Nothing left to run is no evidence, not a pass."""
        result = self.run_pipeline([], self.payload())
        self.assertEqual(result["status"], "fail")
        self.assertIn("no case ran for this required check", result["tail"])

    def test_an_optional_case_is_still_skipped_with_its_reason(self):
        """R11: the one permitted skip is the one the case itself declares, and it is reported."""
        missing = self.root / "not-on-this-machine"
        cases = [{"id": "optional", "kind": "binding", "project": str(missing), "task": "t", "expect": [],
                  "optional": True}]
        result = self.run_pipeline(cases, self.payload())
        self.assertEqual(result["status"], "fail")  # ...and with nothing left, the required check still fails
        self.assertIn("optional project is not present on this machine", result["tail"])
        self.assertIn("no case ran for this required check", result["tail"])

    def test_multiple_cases_a_failing_expectation_and_the_private_canary(self):
        cases = [
            {"id": "p1", "kind": "binding", "project": str(self.project),
             "task": "bind the alpha and beta notes", "expect": ["ref-001", "ref-002"]},
            {"id": "p2-missing", "kind": "binding", "project": str(self.project),
             "task": "bind a reference that is not there", "expect": ["ref-999"]},
            {"id": "p3-canary", "kind": "binding", "project": str(self.project),
             "task": "bind the notes", "expect": ["ref-001"], "absent": ["ref-canary-private-777"]},
            {"id": "p4", "kind": "binding", "project": str(self.project),
             "task": "bind the beta note", "expect": ["ref-002"], "absent": ["ref-999"]},
        ]
        result = self.run_pipeline(cases, self.payload())
        self.assertEqual(result["status"], "fail")
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"], counts["skipped"]),
                         (4, 2, 2, 0, 0))
        self.assertIn("expected item missing (1)", result["tail"])
        self.assertIn("excluded item present (1)", result["tail"])

        # the worker came from the real bundled layout (no COSMOS_VAULT_INSTALL), once per case
        log_path = self.bundle / "tools" / "stub-worker-log.jsonl"
        records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(records), 4)
        tasks = [case["task"] for case in cases]
        for record in records:
            self.assertEqual(record["call"], "bind_candidate")
            self.assertIn(record["task"], tasks)
            # only disposable copies beneath the job workspace, plus the bundle it runs in
            self.assertTrue(Path(record["candidate"]).is_relative_to(Path(record["workspace"])))
            self.assertTrue(Path(record["project_copy"]).is_relative_to(Path(record["workspace"])))
            self.assertEqual(record["protected_root"], str(self.bundle))
            self.assertEqual(record["dependency_dirs"], [str(self.bundle / "bin")])
            self.assertEqual(record["python"], gate.sys.executable)
        logged = log_path.read_text(encoding="utf-8")
        # the private expectations and the canary never cross to the child: only the task text does
        self.assertNotIn("ref-999", logged)
        self.assertNotIn("ref-canary-private-777", logged)
        self.assertNotIn("expect", logged)

    def test_a_run_where_every_case_passes_is_a_pass(self):
        cases = [{"id": "ok", "kind": "binding", "project": str(self.project),
                  "task": "bind the alpha note", "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, self.payload())
        self.assertEqual(result["status"], "pass")
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"]), (1, 1, 0, 0))

    def test_a_required_project_that_is_absent_fails_beside_a_passing_case(self):
        """R11: a required case whose project is not on this machine is a FAILURE, even while another case passes, so the
        summary can never read as full required coverage from a partial one. The reviewer reproduced a mixed run passing
        while a required case was skipped."""
        absent = self.root / "not-on-this-machine"
        cases = [{"id": "absent", "kind": "binding", "project": str(absent), "task": "t", "expect": ["x"]},
                 {"id": "ok", "kind": "binding", "project": str(self.project), "task": "bind the alpha note",
                  "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, self.payload())
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"], counts["skipped"]),
                         (2, 1, 1, 0, 0))
        self.assertEqual(result["status"], "fail")
        self.assertIn("required project is not present", result["tail"])
        # one passing case cannot hide the missing required coverage
        self.assertIn("required", result["tail"].split("reasons:")[1][:60])

    def test_all_required_cases_absent_is_a_failure_not_a_pass(self):
        absent = self.root / "not-on-this-machine"
        cases = [{"id": "absent", "kind": "binding", "project": str(absent), "task": "t", "expect": ["x"]}]
        result = self.run_pipeline(cases, self.payload())
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["failed"], counts["skipped"]), (1, 1, 0))
        self.assertEqual(result["status"], "fail")

    def test_a_required_project_that_cannot_be_copied_fails_and_never_becomes_a_quiet_omission(self):
        detached = self.root / "detached"
        detached.mkdir()
        (detached / "notes.txt").write_text("no manifest\n", encoding="utf-8")
        cases = [{"id": "detached", "kind": "binding", "project": str(detached), "task": "t", "expect": []},
                 {"id": "ok", "kind": "binding", "project": str(self.project), "task": "bind the alpha note",
                  "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, self.payload())
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"], counts["skipped"]),
                         (2, 1, 1, 0, 0))
        self.assertEqual(result["status"], "fail")  # a required project that cannot be copied is a failure
        self.assertIn("could not be copied", result["tail"])

    def test_only_an_explicitly_optional_project_may_be_skipped(self):
        detached = self.root / "detached"
        detached.mkdir()
        (detached / "notes.txt").write_text("no manifest\n", encoding="utf-8")
        cases = [{"id": "optional", "kind": "binding", "project": str(detached), "task": "t", "expect": [],
                  "optional": True},
                 {"id": "ok", "kind": "binding", "project": str(self.project), "task": "bind the alpha note",
                  "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, self.payload())
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["skipped"]), (1, 1, 0, 1))
        self.assertEqual(result["status"], "pass")  # the only permitted skip is the one the case itself declares

    def test_an_absent_required_project_fails_even_beside_a_passing_case(self):
        cases = [{"id": "absent", "kind": "binding", "project": str(self.root / "not-present"), "task": "t",
                  "expect": []},
                 {"id": "ok", "kind": "binding", "project": str(self.project), "task": "bind the alpha note",
                  "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, self.payload())
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"], counts["skipped"]),
                         (2, 1, 1, 0, 0))
        self.assertEqual(result["status"], "fail")
        self.assertIn("required project is not present", result["tail"])

    def test_a_required_check_whose_cases_are_all_skipped_is_still_a_failure(self):
        """An absent project never passes a required check quietly: with nothing run, the check fails."""
        cases = [{"id": "absent", "kind": "binding", "project": str(self.root / "not-present"), "task": "t",
                  "expect": [], "optional": True}]
        result = self.run_pipeline(cases, self.payload())
        self.assertEqual(result["status"], "fail")
        self.assertIn("no case ran for this required check", result["tail"])

    def test_a_clone_error_on_a_required_existing_project_fails_beside_a_passing_case(self):
        broken = self.root / "broken"
        broken.mkdir()
        (broken / "cosmos.environment.json").write_text('{"world": "fixture"}\n', encoding="utf-8")
        (broken / ".git").write_text("gitdir: C:/cosmos-objects-that-do-not-exist\n", encoding="utf-8")
        cases = [{"id": "broken", "kind": "binding", "project": str(broken), "task": "t", "expect": []},
                 {"id": "ok", "kind": "binding", "project": str(self.project), "task": "bind the alpha note",
                  "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, self.payload())
        counts = json.loads(result["tail"].split(" reasons:")[0])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"]), (2, 1, 1, 0))
        self.assertEqual(result["status"], "fail")
        self.assertIn("the local clone failed", result["tail"])

    def test_a_clone_timeout_on_a_required_project_fails_that_case(self):
        from tools import cosmos_gate_holdout as holdout
        case = {"id": "slow", "kind": "binding", "project": str(self.project), "task": "t", "expect": []}
        scratch = Path(tempfile.mkdtemp(prefix="clone-timeout-", dir=self.root))
        expired = holdout.subprocess.TimeoutExpired(["git", "clone"], 300)
        with mock.patch.object(holdout.subprocess, "run", side_effect=expired):
            status, reason = holdout.run_case(case, scratch)
        self.assertEqual(status, "fail")
        self.assertIn("timed out", reason)

    def test_an_unknown_verdict_is_counted_as_a_failure(self):
        from tools import cosmos_gate_holdout as holdout
        cases = self.root / "unknown-cases.json"
        cases.write_text(json.dumps({"cases": [{"id": "x", "kind": "binding", "project": str(self.project),
                                               "task": "t", "expect": []}]}), encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(holdout, "run_case", return_value=("deferred", "an unknown verdict")), \
             contextlib.redirect_stdout(out):
            holdout.main(["holdout", str(cases)])
        counts = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"]), (1, 0, 1))

    def test_a_child_pass_claim_cannot_replace_the_parent_comparison(self):
        cases = [{"id": "claim", "kind": "binding", "project": str(self.project), "task": "bind the alpha note",
                  "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, {"items": [], "passed": True, "count": 3, "sha256": "0" * 64})
        self.assertEqual(result["status"], "fail")
        self.assertIn("claim instead of a binding", result["tail"])

    def test_each_case_gets_a_fresh_candidate_and_project_copy(self):
        (self.bundle / "tools" / "cosmos_vault_worker.py").write_text(FRESHNESS_STUB, encoding="utf-8")
        gate.vault._worker_cache.clear()
        (self.worktree / "tools" / "sentinel.txt").write_text("original", encoding="utf-8")
        cases = [{"id": "one", "kind": "binding", "project": str(self.project), "task": "first",
                  "expect": ["ref-001"]},
                 {"id": "two", "kind": "binding", "project": str(self.project), "task": "second",
                  "expect": ["ref-001"]}]
        result = self.run_pipeline(cases, {})
        self.assertEqual(result["status"], "pass", result["tail"])
        records = [json.loads(line) for line in
                   (self.bundle / "tools" / "freshness-log.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([record["task"] for record in records], ["first", "second"])
        self.assertEqual([record["candidate"] for record in records], ["original", "original"])
        self.assertEqual([record["project"] for record in records], ["fixture\n", "fixture\n"])

    def _link(self, target: Path, link: Path) -> None:
        try:
            os.symlink(target, link, target_is_directory=target.is_dir())
        except OSError:
            done = gate.subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                       capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                self.skipTest("this machine can create neither a symlink nor a junction")

    def test_a_candidate_link_to_a_private_canary_is_refused_before_copying(self):
        canary_dir = self.root / "private-holdout"
        canary_dir.mkdir()
        (canary_dir / "cases.json").write_text('{"expect": ["ref-private-canary-913"]}', encoding="utf-8")
        link = self.worktree / "tools" / "private"
        self._link(canary_dir, link)
        self.addCleanup(lambda: link.unlink() if link.exists() or link.is_symlink() else None)
        from tools import cosmos_gate_holdout as holdout
        scratch = Path(tempfile.mkdtemp(prefix="canary-case-", dir=self.root))
        case = {"id": "leak", "kind": "binding", "project": str(self.project), "task": "bind",
                "expect": ["ref-private-canary-913"]}
        status, reason = holdout.run_case(case, scratch, candidate_root=str(self.worktree))
        self.assertEqual(status, "fail")
        self.assertIn("refused before copying", reason)
        self.assertNotIn("ref-private-canary-913", reason)
        self.assertFalse((self.bundle / "tools" / "stub-worker-log.jsonl").exists(),
                         "the worker ran on a candidate that carried a link")
        copied = [path for path in scratch.rglob("*") if path.is_file() and
                  b"ref-private-canary-913" in path.read_bytes()]
        self.assertEqual(copied, [])  # no canary bytes reached the case workspace


class LessonsBranchRebuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._template_dir = tempfile.TemporaryDirectory(prefix="test-lessons-rebuild-tpl-")
        root = Path(cls._template_dir.name)
        cls._template_origin = root / "origin.git"
        cls._template_clone = root / "init_clone"
        gate.subprocess.run(["git", "init", "--bare", "-q", str(cls._template_origin)], check=True)
        gate.subprocess.run(["git", "clone", "-q", str(cls._template_origin), str(cls._template_clone)], check=True)
        gate.subprocess.run(["git", "-C", str(cls._template_clone), "checkout", "-q", "-b", gate.MAIN], check=True)
        (cls._template_clone / gate.MEMORY_FILE).write_text(
            '{"id": "m0", "kind": "lesson", "statement": "main initial lesson", "provenance": {"harness": "cli"}}\n',
            encoding="utf-8"
        )
        gate.subprocess.run(["git", "-C", str(cls._template_clone), "add", "."], check=True)
        gate.subprocess.run(["git", "-C", str(cls._template_clone), "-c", "user.name=test", "-c", "user.email=test@example.com",
                             "commit", "-q", "-m", "init main"], check=True)
        gate.subprocess.run(["git", "-C", str(cls._template_clone), "push", "-q", "origin", gate.MAIN], check=True)
        gate.subprocess.run(["git", "-C", str(cls._template_clone), "remote", "set-url", "origin",
                             "__ORIGIN_PLACEHOLDER__"], check=True)

    @classmethod
    def tearDownClass(cls):
        cls._template_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="test-lessons-rebuild-")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.origin = self.root / "origin.git"
        shutil.copytree(self._template_origin, self.origin)
        self.records_file = self.root / "records.json"
        self.forge = gate.LocalForge(self.origin, self.records_file)
        init_clone = self.root / "init_clone"
        shutil.copytree(self._template_clone, init_clone)
        cfg = init_clone / ".git" / "config"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("__ORIGIN_PLACEHOLDER__", self.origin.as_posix()),
                       encoding="utf-8")
        self.init_clone = init_clone

    def _show(self, ref_file: str) -> str:
        done = gate.subprocess.run(["git", "--git-dir", str(self.origin), "show", ref_file],
                                   capture_output=True, text=True)
        return done.stdout if done.returncode == 0 else ""

    def test_record_lesson_rebuilds_branch_after_main_moves_and_appends_cleanly(self):
        from tools import cosmos_gate_governance as governance
        res1 = self.forge.push_lesson("Lesson L1: gate check 1 failed", [], "evidence-1")
        self.assertIn("recorded on", res1)

        mem_path = self.init_clone / gate.MEMORY_FILE
        with mem_path.open("a", encoding="utf-8") as f:
            f.write('{"id": "m1", "kind": "decision", "statement": "main decision line", "provenance": {"harness": "cli"}}\n')
        gate.subprocess.run(["git", "-C", str(self.init_clone), "add", gate.MEMORY_FILE], check=True)
        gate.subprocess.run(["git", "-C", str(self.init_clone), "-c", "user.name=test", "-c", "user.email=test@example.com",
                             "commit", "-q", "-m", "main moved"], check=True)
        gate.subprocess.run(["git", "-C", str(self.init_clone), "push", "-q", "origin", gate.MAIN], check=True)

        res2 = self.forge.push_lesson("Lesson L2: gate check 2 failed", [], "evidence-2")
        self.assertIn("recorded on", res2)
        self.assertIn("1 carried", res2)

        main_file = self._show(f"refs/heads/{gate.MAIN}:{gate.MEMORY_FILE}")
        lessons_file = self._show(f"refs/heads/{gate.LESSON_BRANCH}:{gate.MEMORY_FILE}")

        self.assertTrue(lessons_file.startswith(main_file),
                        f"lessons branch must start with main file.\nMain:\n{main_file}\nLessons:\n{lessons_file}")
        self.assertEqual(lessons_file.count("Lesson L1: gate check 1 failed"), 1)
        self.assertEqual(lessons_file.count("Lesson L2: gate check 2 failed"), 1)

        result = governance.lesson_rows_result(main_file, lessons_file, [gate.MEMORY_FILE])
        self.assertEqual(result["status"], "pass", f"lesson_rows_result failed: {result}")

    def test_non_gate_line_on_old_lessons_branch_is_not_carried_over(self):
        res1 = self.forge.push_lesson("Lesson L1: legitimate gate lesson", [], "evidence-1")
        self.assertIn("recorded on", res1)

        lessons_clone = self.root / "lessons_clone"
        gate.subprocess.run(["git", "clone", "-q", "-b", gate.LESSON_BRANCH, str(self.origin), str(lessons_clone)], check=True)
        with (lessons_clone / gate.MEMORY_FILE).open("a", encoding="utf-8") as f:
            f.write('{"id": "alien1", "kind": "lesson", "statement": "alien harness lesson", "provenance": {"harness": "cli"}}\n')
            f.write('{"id": "alien2", "kind": "decision", "statement": "alien decision", "provenance": {"harness": "cosmos-gate"}}\n')
            f.write("arbitrary non-json text\n")
        gate.subprocess.run(["git", "-C", str(lessons_clone), "add", gate.MEMORY_FILE], check=True)
        gate.subprocess.run(["git", "-C", str(lessons_clone), "-c", "user.name=test", "-c", "user.email=test@example.com",
                             "commit", "-q", "-m", "inject non-gate lines"], check=True)
        gate.subprocess.run(["git", "-C", str(lessons_clone), "push", "-q", "origin", gate.LESSON_BRANCH], check=True)

        res2 = self.forge.push_lesson("Lesson L2: next gate lesson", [], "evidence-2")
        self.assertIn("recorded on", res2)

        lessons_file = self._show(f"refs/heads/{gate.LESSON_BRANCH}:{gate.MEMORY_FILE}")
        self.assertNotIn("alien harness lesson", lessons_file)
        self.assertNotIn("alien decision", lessons_file)
        self.assertNotIn("arbitrary non-json text", lessons_file)
        self.assertIn("Lesson L1: legitimate gate lesson", lessons_file)
        self.assertIn("Lesson L2: next gate lesson", lessons_file)

    def test_recording_same_lesson_twice_leaves_file_unchanged(self):
        res1 = self.forge.push_lesson("Lesson L_idempotent: exactly once", [], "evidence-once")
        self.assertIn("recorded on", res1)

        sha_before = gate.subprocess.run(
            ["git", "--git-dir", str(self.origin), "rev-parse", f"refs/heads/{gate.LESSON_BRANCH}"],
            capture_output=True, text=True, check=True
        ).stdout.strip()
        content_before = self._show(f"refs/heads/{gate.LESSON_BRANCH}:{gate.MEMORY_FILE}")

        res2 = self.forge.push_lesson("Lesson L_idempotent: exactly once", [], "evidence-once")
        self.assertIn("not recorded", res2)

        sha_after = gate.subprocess.run(
            ["git", "--git-dir", str(self.origin), "rev-parse", f"refs/heads/{gate.LESSON_BRANCH}"],
            capture_output=True, text=True, check=True
        ).stdout.strip()
        content_after = self._show(f"refs/heads/{gate.LESSON_BRANCH}:{gate.MEMORY_FILE}")

        self.assertEqual(sha_after, sha_before)
        self.assertEqual(content_after, content_before)


class ForcedPRFetchTests(unittest.TestCase):
    """X-013 / X-126: GitHubForge.fetch uses forced refspec (+pull/N/head:refs/gate/pr-N) so a rewritten PR head can be fetched."""

    def test_rewritten_pr_head_is_fetched_with_forced_refspec(self):
        with tempfile.TemporaryDirectory(prefix="test-forced-pr-fetch-") as td:
            root = Path(td)
            bare = root / "remote.git"
            gate.subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
            tree = gate._git(["write-tree"], cwd=bare).strip()
            c1 = gate._git(["commit-tree", tree, "-m", "initial head"], cwd=bare).strip()
            gate._git(["update-ref", "refs/pull/42/head", c1], cwd=bare)

            cache = root / "cache"
            cache.mkdir()
            gate._git(["init", "-q", str(cache)])
            gate._git(["remote", "add", "origin", str(bare)], cwd=cache)

            captured: list[list[str]] = []
            orig_git = gate._git

            def spy_git(cmd: list[str], *a: Any, **kw: Any) -> str:
                captured.append(list(cmd))
                return orig_git(cmd, *a, **kw)

            forge = gate.GitHubForge("test/repo")
            with mock.patch("tools.cosmos_gate._git", side_effect=spy_git):
                sha1 = forge.fetch({"number": 42}, cache)
            self.assertEqual(sha1, c1)

            # Rewrite the PR head in the remote bare repo (non-fast-forward)
            c2 = gate._git(["commit-tree", tree, "-m", "rewritten head (force pushed)"], cwd=bare).strip()
            self.assertNotEqual(c1, c2)
            gate._git(["update-ref", "refs/pull/42/head", c2], cwd=bare)

            # Second fetch must succeed and update refs/gate/pr-42 to c2
            captured.clear()
            with mock.patch("tools.cosmos_gate._git", side_effect=spy_git):
                sha2 = forge.fetch({"number": 42}, cache)

            self.assertEqual(sha2, c2)
            ref_sha = gate._git(["rev-parse", "refs/gate/pr-42"], cwd=cache).strip()
            self.assertEqual(ref_sha, c2)

            # Assert the refspec starts with '+'
            fetch_calls = [c for c in captured if len(c) >= 3 and c[0] == "fetch"]
            self.assertTrue(fetch_calls, "no git fetch command captured")
            refspec = fetch_calls[-1][-1]
            self.assertTrue(refspec.startswith("+"), f"refspec does not start with '+': {refspec}")
            self.assertEqual(refspec, "+pull/42/head:refs/gate/pr-42")


class ForcedFetchAndErrorTests(unittest.TestCase):
    """X-013: the PR's ref is fetched with a forced update, and the gate reports git's real message, not the credential-helper
    noise a machine prints first."""

    def test_the_pr_ref_is_fetched_with_a_leading_plus(self):
        self.assertEqual(gate.pr_fetch_refspec(369), "+pull/369/head:refs/gate/pr-369")

    def test_the_credential_helper_noise_is_dropped_and_the_real_reason_kept(self):
        stderr = ("git: 'credential-manager-core' is not a git command. See 'git --help'.\n"
                  " ! [rejected]        refs/gate/pr-369 -> refs/gate/pr-369 (non-fast-forward)\n")
        cleaned = gate.clean_git_stderr(stderr)
        self.assertNotIn("credential-manager", cleaned)
        self.assertIn("(non-fast-forward)", cleaned)

    def test_an_empty_or_noise_only_stderr_is_empty(self):
        self.assertEqual(gate.clean_git_stderr(""), "")
        self.assertEqual(gate.clean_git_stderr("git: 'credential-manager-core' is not a git command.\n"), "")


class ApprovalStateKeyTests(unittest.TestCase):
    """X-014: a head is skipped only when it was judged under the owner's approval state it has now."""

    def test_a_refusal_for_a_missing_approval_is_judged_again_once_approved(self):
        refused = {"sha": "abc", "verdict": "failure", "approval": None}
        self.assertTrue(gate.already_judged(refused, "abc", None), "nothing changed: skipped")
        self.assertFalse(gate.already_judged(refused, "abc", "abc"), "the owner approved this head: judged again")

    def test_a_new_head_is_always_judged(self):
        self.assertFalse(gate.already_judged({"sha": "abc", "approval": None}, "def", None))

    def test_a_head_judged_before_approvals_were_recorded_is_still_skipped(self):
        self.assertTrue(gate.already_judged({"sha": "abc", "verdict": "success"}, "abc", None))


class ApprovalRoundTests(LocalGate):
    """X-014 on a real round (run_once over a temporary git origin and gate home): the owner's approval after a refusal is acted
    on at the next round, with no --force; a head already judged under the approval it has now is not judged again."""

    def test_a_refusal_for_a_missing_approval_is_judged_again_once_the_owner_approves(self):
        sha = self.open_pr(7, "feature/needs-approval", {TRUST_FILE: "X = 1\n"})
        first = self.round()[7]
        self.assertEqual(first["verdict"], gate.FAILURE)
        self.assertTrue(any("needs owner approval" in r for r in first["reasons"]), first["reasons"])
        self.assertFalse(self.marker.exists(), "refused before any check ran")
        again = self.round()[7]
        self.assertEqual(again.get("reason"), "this head SHA was already checked", "nothing changed: not judged again")
        gate.approve(self.forge.repo(), 7, sha, "owner")
        judged = self.round()[7]
        self.assertFalse(judged.get("skipped"), "the owner approved this head: the next round judges it")
        self.assertFalse(any("needs owner approval" in r for r in judged["reasons"]), judged["reasons"])
        self.assertTrue(judged["approved"])

    def test_a_head_judged_under_its_approval_is_not_judged_again_for_nothing(self):
        sha = self.open_pr(8, "feature/approved", {TRUST_FILE: "X = 1\n"})
        gate.approve(self.forge.repo(), 8, sha, "owner")
        self.assertFalse(self.round()[8].get("skipped"))
        self.assertTrue(self.round()[8].get("skipped"), "judged under its approval: skipped")
        gate.approve(self.forge.repo(), 8, sha, "owner (again)")  # the same head, approved again
        self.assertTrue(self.round()[8].get("skipped"), "the same approval of the same head changes nothing")

    def test_a_new_head_is_always_judged(self):
        self.open_pr(10, "feature/moves", {TRUST_FILE: "X = 1\n"})
        self.round()
        self.commit_to("feature/moves", {TRUST_FILE: "X = 2\n"})
        self.assertFalse(self.round()[10].get("skipped"))


class EffectiveProfileRoundTests(LocalGate):
    """X-104: the real serve/run_once path adopts a changed profile once, then skips.

    Every origin, profile, approval, event and check marker belongs to LocalGate's
    disposable fixture. No installed service or private holdout is consulted.
    """

    def run_service(self, rounds, after_round):
        from tools import cosmos_gate_service
        path = self.gate_home / "profile.json"
        path.write_text(json.dumps(self.profile), encoding="utf-8")
        observed = []

        def completed(results):
            observed.append(results)
            if len(observed) == 1:
                self.assertFalse(any(row.get("error") for row in results), results)
            after_round(len(observed), path)

        with mock.patch.object(gate, "forge_for", return_value=self.forge), \
                mock.patch.object(cosmos_gate_service, "record_round", side_effect=completed), \
                contextlib.redirect_stdout(io.StringIO()):
            result = gate.main(["serve", "--forge", "local", "--origin", str(self.origin),
                                "--records", str(self.records), "--profile", str(path),
                                "--interval-seconds", "0", "--max-rounds", str(rounds)])
        self.assertEqual(result, 0)
        return observed

    def test_a_changed_profile_runs_its_new_check_for_an_unchanged_legacy_head_once(self):
        sha = self.open_pr(21, "feature/profile-context", {"src/new.txt": "new\n"},
                           body=CLAIM + "\nCode-features: src/new.txt")
        added_marker = self.temp / "new-required-ran.txt"
        updated = copy.deepcopy(self.profile)
        updated["required"].append({"name": "test:new-required", "class": "test", "always": True,
                                    "argv": [sys.executable, "-c",
                                             f"open({str(added_marker)!r}, 'a').write('ran')"]})

        def after(round_number, path):
            if round_number == 1:
                # Model the installed version's persisted verdict, which had no
                # profile identity. It must not hide the newly registered check.
                gate.state_update(lambda state: state[f"{self.forge.repo()}#21"].pop("profile_sha256", None))
                path.write_text(json.dumps(updated), encoding="utf-8")

        rounds = self.run_service(3, after)
        self.assertEqual(rounds[0][0]["verdict"], gate.FAILURE)
        self.assertEqual(rounds[1][0]["sha"], sha)
        self.assertFalse(rounds[1][0].get("skipped"))
        self.assertTrue(added_marker.exists(), "the updated profile selected and ran its new required check")
        self.assertEqual(added_marker.read_text(), "ran", "the new required check ran exactly once")
        self.assertTrue(any(step["name"] == "test:new-required" and step["status"] == "pass"
                            for step in rounds[1][0]["checks"]))
        self.assertEqual(rounds[1][0]["profile"]["sha256"], gate.profile_hash(updated))
        self.assertTrue(rounds[1][0]["profile"]["approved"],
                        "the existing non-weakening path approved the added check")
        self.assertEqual((gate.vault.read_baseline(gate.rules_home()) or {}).get("accepted_sha256"),
                         gate.profile_hash(updated), "the accepted-profile baseline advanced to the stronger profile")
        self.assertTrue(rounds[2][0]["skipped"], "unchanged context does not blindly rerun")
        self.assertEqual(self.state()[f"{self.forge.repo()}#21"]["profile_sha256"], gate.profile_hash(updated))

    def test_a_legacy_verdict_migrates_once_even_when_the_profile_is_unchanged(self):
        self.open_pr(22, "feature/legacy-context", {"src/new.txt": "new\n"})
        first = self.round()[22]
        self.assertNotIn("error", first, first)
        gate.state_update(lambda state: state[f"{self.forge.repo()}#22"].pop("profile_sha256", None))
        second = self.round()[22]
        self.assertFalse(second.get("skipped"), "legacy state cannot establish which checks ran")
        self.assertTrue(self.round()[22].get("skipped"), "the migrated verdict has a stable context")

    def test_a_profile_change_does_not_bypass_missing_head_approval(self):
        self.open_pr(23, "feature/trust-context", {TRUST_FILE: "X = 1\n"})
        first = self.round()[23]
        self.assertNotIn("error", first, first)
        self.assertTrue(any("needs owner approval" in reason for reason in first["reasons"]))
        self.profile["required"].append({"name": "test:new", "always": True, "argv": [sys.executable, "-c", "pass"]})
        second = self.round()[23]
        self.assertTrue(any("needs owner approval" in reason for reason in second["reasons"]))
        self.assertFalse(self.marker.exists(), "a profile context never authorizes a trust head")
        self.assertTrue(self.round()[23].get("skipped"))

    def test_a_weaker_replacement_profile_is_refused_without_running_checks(self):
        self.open_pr(24, "feature/weaker-context", {"src/new.txt": "new\n"},
                     body=CLAIM + "\nCode-features: src/new.txt")

        def after(round_number, path):
            if round_number == 1:
                weaker = copy.deepcopy(self.profile)
                weaker["required"] = []
                path.write_text(json.dumps(weaker), encoding="utf-8")

        rounds = self.run_service(3, after)
        self.assertEqual(rounds[1][0]["verdict"], gate.FAILURE)
        self.assertTrue(any("profile" in reason for reason in rounds[1][0]["reasons"]))
        self.assertEqual(rounds[1][0]["checks"], [])
        self.assertEqual(self.marker.read_text(), "ran", "the old profile was not silently reused")
        self.assertTrue(rounds[2][0]["skipped"])

    def test_a_malformed_replacement_profile_fails_the_round_closed(self):
        self.open_pr(25, "feature/malformed-context", {"src/new.txt": "new\n"},
                     body=CLAIM + "\nCode-features: src/new.txt")

        def after(round_number, path):
            if round_number == 1:
                path.write_text("{ malformed", encoding="utf-8")

        rounds = self.run_service(2, after)
        self.assertIn("round failed", rounds[1][0]["error"])
        self.assertEqual(self.marker.read_text(), "ran", "the old profile did not run again")


class DeclaredInputsAreNotNarrowedTests(unittest.TestCase):
    """X-131: what a check's pass is reused on (its declared inputs, F-015 PR A) is part of the profile's strength. The
    not-weaker rule must see a list narrowed to less than it keyed on, or the gate would adopt that list with no owner click."""

    DEMO = {"name": "demo:x", "class": "demo", "always": True, "argv": ["python", "scripts/demo/x.py"],
            "declared_inputs": ["tools/", "runtime/", "scripts/demo/x.py"]}

    def profile(self, **changes):
        return {"strict": True, "required": [{**copy.deepcopy(self.DEMO), **changes}], "advisory": []}

    def weakened(self, **changes):
        return profile_rules.weakenings(self.profile(), self.profile(**changes))

    def test_narrowing_the_list_to_the_demos_own_script_is_weaker(self):
        found = self.weakened(declared_inputs=["scripts/demo/x.py"])
        self.assertEqual(len(found), 1, found)
        for text in ("declared inputs", "demo:x", "tools/", "runtime/"):
            self.assertIn(text, found[0]["reason"])
        self.assertTrue(found[0]["alternative"])

    def test_replacing_the_list_with_an_unrelated_file_is_weaker(self):
        self.assertTrue(self.weakened(declared_inputs=["docs/notes.md"]))

    def test_a_directory_replaced_by_a_file_inside_it_is_weaker(self):
        self.assertTrue(self.weakened(declared_inputs=["tools/cosmos_bind.py", "runtime/", "scripts/demo/x.py"]))

    def test_an_entry_without_the_trailing_slash_names_a_file_not_a_directory(self):
        self.assertTrue(self.weakened(declared_inputs=["tools", "runtime/", "scripts/demo/x.py"]))

    def test_a_wider_list_or_the_same_list_in_another_order_is_not_weaker(self):
        self.assertEqual(self.weakened(declared_inputs=["tools/", "runtime/", "scripts/", "docs/"]), [])
        self.assertEqual(self.weakened(declared_inputs=["scripts/demo/x.py", "runtime/", "tools/"]), [])

    def test_a_file_replaced_by_its_directory_is_not_weaker(self):
        old = self.profile(declared_inputs=["tools/cosmos_bind.py"])
        new = self.profile(declared_inputs=["tools/"])
        self.assertEqual(profile_rules.weakenings(old, new), [])

    def test_dropping_the_list_on_an_always_run_check_keys_it_on_the_whole_tree_and_is_not_weaker(self):
        new = self.profile()
        del new["required"][0]["declared_inputs"]
        self.assertEqual(profile_rules.weakenings(self.profile(), new), [])

    def test_dropping_the_list_under_a_path_filter_that_does_not_cover_it_is_weaker(self):
        old = self.profile(always=False, when_changed=["tools/"])
        new = copy.deepcopy(old)
        del new["required"][0]["declared_inputs"]
        self.assertTrue(profile_rules.weakenings(old, new), "the filter keeps tools/ only; runtime/ and the script were keys")

    def real_first_lists(self):
        """main's real profile, and the profile before F-015 PR A: the same checks without declared inputs."""
        from tools import cosmos_gate_service as service
        new = service.strict_profile("python")
        old = copy.deepcopy(new)
        for step in old["required"]:
            step.pop("declared_inputs", None)
        return old, new

    def test_the_lists_pr_484_shipped_are_admitted_as_first_inputs(self):
        """The one admitted case: F-015 PR A gave the five always-run demos these lists (approved with PR #484), and the accepted
        baseline can only move up, so it must be able to absorb that profile."""
        old, new = self.real_first_lists()
        self.assertEqual(profile_rules.weakenings(old, new), [])

    def test_a_first_list_wider_than_pr_484s_is_admitted(self):
        """Wider is stricter (more changes re-run the check), so it cannot weaken what the owner approved."""
        old, new = self.real_first_lists()
        for name in profile_rules.APPROVED_FIRST_DECLARED_INPUTS:
            next(s for s in new["required"] if s["name"] == name)["declared_inputs"].append("docs/")
        self.assertEqual(profile_rules.weakenings(old, new), [])

    def test_a_first_list_narrower_than_pr_484s_is_refused(self):
        """Every entry matters: dropping any one entry of any of the five lists is refused, naming the check."""
        old, new = self.real_first_lists()
        for name, approved in profile_rules.APPROVED_FIRST_DECLARED_INPUTS.items():
            for entry in approved:
                with self.subTest(check=name, dropped=entry):
                    narrower = copy.deepcopy(new)
                    step = next(s for s in narrower["required"] if s["name"] == name)
                    step["declared_inputs"] = [p for p in step["declared_inputs"] if p != entry]
                    found = profile_rules.weakenings(old, narrower)
                    self.assertEqual(len(found), 1, found)
                    self.assertIn(name, found[0]["reason"])
                    self.assertIn("declared inputs", found[0]["reason"])

    def test_a_different_first_list_for_the_five_demos_is_refused(self):
        old, new = self.real_first_lists()
        for name in profile_rules.APPROVED_FIRST_DECLARED_INPUTS:
            with self.subTest(check=name):
                different = copy.deepcopy(new)
                next(s for s in different["required"] if s["name"] == name)["declared_inputs"] = ["docs/notes.md"]
                self.assertEqual(len(profile_rules.weakenings(old, different)), 1)

    def test_any_other_check_gaining_a_first_list_is_refused(self):
        """The owner's condition: no list other than the five PR #484 shipped is admitted, however the check is classed."""
        for label, changes in (("an always-run demo that is not one of the five", {}),
                               ("a test check", {"class": "test", "always": True}),
                               ("a path-scoped demo", {"always": False, "when_changed": ["tools/"]})):
            with self.subTest(label):
                old = self.profile(**changes)
                del old["required"][0]["declared_inputs"]
                found = profile_rules.weakenings(old, self.profile(**changes))
                self.assertEqual(len(found), 1, found)
                self.assertIn("declared inputs", found[0]["reason"])

    def test_the_admitted_lists_are_carried_by_the_real_profile(self):
        """Drift guard: the profile must carry every approved entry, or adopting it would need the owner (and the baseline could
        then never absorb it)."""
        from tools import cosmos_gate_service as service
        carried = {s["name"]: s.get("declared_inputs") or [] for s in service.strict_profile("python")["required"]}
        self.assertEqual(sorted(profile_rules.APPROVED_FIRST_DECLARED_INPUTS), sorted(
            name for name, entries in carried.items() if entries))
        for name, approved in profile_rules.APPROVED_FIRST_DECLARED_INPUTS.items():
            with self.subTest(check=name):
                self.assertEqual([p for p in approved if p not in carried[name]], [])

    def test_the_real_profile_cannot_have_its_declared_inputs_narrowed_unseen(self):
        from tools import cosmos_gate_service as service
        old = service.strict_profile("python")
        new = copy.deepcopy(old)
        narrowed = []
        for step in new["required"]:
            if step.get("declared_inputs"):
                step["declared_inputs"] = [p for p in step["declared_inputs"] if p.startswith("scripts/demo/")]
                narrowed.append(step["name"])
        self.assertGreaterEqual(len(narrowed), 5, "the five always-run demos carry declared inputs (F-015 PR A)")
        seen = [w["reason"] for w in profile_rules.weakenings(old, new)]
        self.assertEqual(len(seen), len(narrowed), seen)


    def test_an_always_run_check_that_gains_a_path_filter_is_weaker(self):
        """Review I3a: it still runs on every PR, but its reuse key (the files under the filter) no longer sees a change outside it."""
        old = self.profile()
        del old["required"][0]["declared_inputs"]
        new = copy.deepcopy(old)
        new["required"][0]["when_changed"] = ["docs/"]
        found = profile_rules.weakenings(old, new)
        self.assertEqual(len(found), 1, found)
        self.assertIn("path filter", found[0]["reason"])

    def test_a_check_judged_on_every_run_that_changes_class_is_weaker(self):
        """Review I3b: a popup or guard check is never reused (cosmos_gate_fast.NEVER_REUSED); any other class is."""
        for old_class in ("popup", "guard"):
            with self.subTest(old_class):
                old = {"strict": True, "advisory": [], "required": [{"name": "c", "class": old_class, "always": True, "argv": []}]}
                new = copy.deepcopy(old)
                new["required"][0]["class"] = "test"
                found = profile_rules.weakenings(old, new)
                self.assertEqual(len(found), 1, found)
                self.assertIn("judged on every run", found[0]["reason"])

    def test_moving_between_the_never_reused_classes_is_not_weaker(self):
        old = {"strict": True, "advisory": [], "required": [{"name": "c", "class": "popup", "always": True, "argv": []}]}
        new = copy.deepcopy(old)
        new["required"][0]["class"] = "guard"
        self.assertEqual(profile_rules.weakenings(old, new), [])

    def test_the_never_reused_classes_the_rule_names_are_the_fast_gates(self):
        from tools import cosmos_gate_fast as fast
        self.assertEqual(tuple(profile_rules.NEVER_REUSED_CLASSES), tuple(fast.NEVER_REUSED))


class LiveProfileFollowsMergedMainTests(unittest.TestCase):
    """X-131: the running gate adopts a merged, provably not weaker change to its own profile by itself. Before, the serve loop
    only read profile.json, which install and ensure_running write, so F-015's declared-input reuse stayed cold. The refresh makes
    the checks profile_stage makes BEFORE it accepts anything, and it moves the baseline only when the write can happen."""

    REPO = "o/r"

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-gate-live-profile-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        # no vault, whatever environment a host gate gives its checks (the siblings of these tests neutralize the same names)
        env = mock.patch.dict(os.environ, {**isolated_gate_env(temp.name), "COSMOS_VAULT_HOME": "",
                                           "COSMOS_VAULT_REQUIRED_PROTOCOL": "", "COSMOS_VAULT_INSTALL": "",
                                           "COSMOS_VAULT_PROTECTED_ROOT": "", "COSMOS_VAULT_ACCEPTED_HOME": "",
                                           "COSMOS_VAULT_SERVICE_SID": "", "COSMOS_VAULT_DEPENDENCIES": ""})
        env.start()
        self.addCleanup(env.stop)
        recorder = mock.patch.object(gate.events, "record")  # the owner's real events log is never written by a test
        self.events = recorder.start()
        self.addCleanup(recorder.stop)
        self.python = str(self.home / "python.exe")
        Path(self.python).write_text("", encoding="utf-8")
        self.path = gate.rules_home() / "profile.json"
        self.live = self.profile()
        self.assertEqual(gate.profile_problems(self.live), [], "the fixture is a valid profile")
        self.install(self.live)
        _sha, approved, _problems, refusals, _state = gate.profile_stage(self.REPO, self.live, dry_run=False)
        self.assertTrue(approved, refusals)  # the live profile is the accepted baseline's first link, as on the owner's machine
        self.events.reset_mock()

    def profile(self, *extra, **demo_changes):
        """A valid strict profile like the owner's: compile, the guard, the mandatory demos and the holdout."""
        def demo(name, **changes):
            return {"name": name, "class": "demo", "always": True,
                    "argv": [self.python, f"scripts/demo/{name.split(':')[1]}.py"], **changes}

        required = [{"name": "compile", "class": "compile", "always": True,
                     "argv": [self.python, "-m", "compileall", "-q", "tools"]},
                    {"name": "repo-write-guard", "class": "guard", "always": True, "argv": []},
                    *[demo(name) for name in gate.MANDATORY_DEMOS], demo("demo:x", **demo_changes), *extra]
        return {"strict": True, "advisory": [], "budget_seconds": 5400, "real_projects": [], "required": required,
                "holdout": {"cases_file": str(self.home / "holdout" / "cases.json")}}

    def install(self, profile):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(profile, indent=1), encoding="utf-8")
        gate.approve_profile(self.REPO, gate.profile_hash(profile), "owner", content=profile)

    def disk(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def baseline(self):
        return vault.read_baseline(gate.rules_home())

    def kinds(self):
        return [call.args[0] for call in self.events.call_args_list]

    def added(self):
        return self.profile({"name": "test:new", "class": "test", "always": True, "argv": [self.python, "-c", "pass"]})

    def weaker(self):
        weaker = self.profile()
        weaker["budget_seconds"] = 60
        return weaker

    def refresh(self, fresh, **kwargs):
        """Run the refresh with main's strict_profile() replaced by ``fresh``; return the result and the interpreters asked for."""
        asked = []

        def strict_profile(python):
            asked.append(python)
            return fresh

        options = {"forge_kind": "github", "runtime_managed": True, **kwargs}
        with mock.patch("tools.cosmos_gate_service.strict_profile", strict_profile):
            return gate.refresh_live_profile(self.REPO, self.path, **options), asked

    def test_a_not_weaker_change_in_main_is_adopted_and_the_baseline_advances(self):
        fresh = self.added()
        result, _asked = self.refresh(fresh)
        self.assertEqual(result["status"], "adopted", result)
        self.assertEqual(self.disk(), fresh)
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(fresh))
        self.assertEqual(self.kinds(), ["profile_auto_approved"])
        self.assertIn("test:new", self.events.call_args.kwargs["detail"], "the event names what changed")

    def test_a_weaker_change_is_not_adopted_and_the_approved_profile_keeps_running(self):
        result, _asked = self.refresh(self.weaker())
        self.assertEqual(result["status"], "owner_needed", result)
        self.assertIn("budget was cut", result["reasons"][0]["reason"])
        self.assertEqual(self.disk(), self.live)
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(self.live))
        self.assertEqual(self.kinds(), ["needs_approval"])

    def test_the_notice_names_the_commands_that_work_and_they_do(self):
        """Review I2: approve-profile approves the profile ON DISK, so the owner first puts main's profile there (cosmos setup)."""
        weaker = self.weaker()
        self.refresh(weaker)
        notice = self.events.call_args.kwargs["detail"]
        self.assertIn("cosmos setup", notice)
        self.assertIn("approve-profile", notice)
        self.install(weaker)  # what `cosmos setup`, then `cosmos gate approve-profile --by owner`, leave behind
        _sha, approved, _problems, refusals, _state = gate.profile_stage(self.REPO, weaker, dry_run=False)
        self.assertTrue(approved, refusals)

    def test_narrowed_declared_inputs_in_main_are_not_adopted(self):
        approved = list(profile_rules.APPROVED_FIRST_DECLARED_INPUTS["demo:m2_attach"])

        def with_inputs(entries):
            profile = self.profile()
            next(s for s in profile["required"] if s["name"] == "demo:m2_attach")["declared_inputs"] = entries
            return profile

        wide = with_inputs(approved)
        self.install(wide)
        _sha, accepted, _problems, refusals, _state = gate.profile_stage(self.REPO, wide, dry_run=False)
        self.assertTrue(accepted, refusals)  # the lists PR #484 shipped are the one admitted case
        result, _asked = self.refresh(with_inputs([p for p in approved if p != "tools/"]))
        self.assertEqual(result["status"], "owner_needed", result)
        self.assertIn("declared inputs", result["reasons"][0]["reason"])
        self.assertEqual(self.disk(), wide)

    def test_a_first_list_on_any_other_check_in_main_is_not_adopted(self):
        result, _asked = self.refresh(self.profile(declared_inputs=["tools/", "scripts/demo/x.py"]))
        self.assertEqual(result["status"], "owner_needed", result)
        self.assertIn("gained declared inputs", result["reasons"][0]["reason"])
        self.assertEqual(self.disk(), self.live)

    def test_changing_the_guard_class_in_main_is_never_adopted(self):
        """The review's C1 example: weakenings() did not compare class, and profile_problems() then found the guard missing.
        The profile is invalid, which is reported before the weakening (the stage checks validity first)."""
        bad = self.profile()
        next(step for step in bad["required"] if step["name"] == "repo-write-guard")["class"] = "other"
        result, _asked = self.refresh(bad)
        self.assertEqual(result["status"], "invalid", result)
        self.assertIn("guard is missing", result["problems"][0])
        self.assertEqual(self.disk(), self.live)
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(self.live))

    def test_a_profile_that_profile_stage_would_refuse_is_never_accepted(self):
        """Review C1-A: acceptance does not call profile_problems, so a profile the rule passes but the stage refuses used to be
        adopted, move the baseline, and then refuse every PR."""
        broken = self.added()
        real = gate.profile_problems
        with mock.patch.object(gate, "profile_problems",
                               side_effect=lambda p: ["the repo-write guard is missing"] if p == broken else real(p)):
            result, _asked = self.refresh(broken)
        self.assertEqual(result["status"], "invalid", result)
        self.assertIn("guard is missing", result["problems"][0])
        self.assertEqual(self.disk(), self.live)
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(self.live))
        self.assertEqual(self.kinds(), ["needs_approval"])
        self.assertIn("strict_profile", self.events.call_args.kwargs["detail"])

    def test_a_write_that_cannot_happen_is_found_before_the_baseline_moves(self):
        """Review C1-B: after an acceptance the old profile on disk is refused ("predates the accepted generation")."""
        with mock.patch.object(gate, "_can_replace", return_value="profile.json is read-only"):
            result, _asked = self.refresh(self.added())
        self.assertEqual(result["status"], "error", result)
        self.assertIn("read-only", result["detail"])
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(self.live))
        self.assertEqual(self.disk(), self.live)

    def test_can_replace_sees_a_read_only_profile_and_leaves_no_probe_behind(self):
        self.assertIsNone(gate._can_replace(self.path))
        os.chmod(self.path, stat.S_IREAD)
        self.addCleanup(os.chmod, self.path, stat.S_IREAD | stat.S_IWRITE)
        reason = gate._can_replace(self.path)
        self.assertEqual(reason is not None, not os.access(self.path, os.W_OK))
        self.assertEqual(sorted(p.name for p in self.path.parent.glob("profile.json.*")), [])

    def test_a_write_that_fails_after_the_acceptance_is_retried_by_the_next_round(self):
        fresh = self.added()
        with mock.patch.object(gate.fast, "write_json_atomic", side_effect=PermissionError("denied")):
            result, _asked = self.refresh(fresh)
        self.assertEqual(result["status"], "pending_write", result)
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(fresh), "accepted, not yet written")
        self.assertEqual(self.disk(), self.live)
        result, _asked = self.refresh(fresh)  # the same acceptance again is idempotent
        self.assertEqual(result["status"], "adopted", result)
        self.assertEqual(self.disk(), fresh)

    def test_an_owner_override_in_force_is_not_replaced(self):
        """Review I1: the owner's weaker profile runs as an override and the baseline floor stays; a refresh must not take it away."""
        weaker = self.weaker()
        self.install(weaker)
        _sha, approved, _problems, refusals, _state = gate.profile_stage(self.REPO, weaker, dry_run=False)
        self.assertTrue(approved, refusals)
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(self.live))
        self.events.reset_mock()
        result, _asked = self.refresh(self.added())  # main's profile is not weaker than the floor
        self.assertEqual(result["status"], "override_in_force", result)
        self.assertEqual(self.disk(), weaker)
        self.assertEqual(self.baseline()["accepted_sha256"], gate.profile_hash(self.live))
        self.events.assert_not_called()

    def test_a_refusal_is_told_once_per_profile_not_every_round(self):
        weaker = self.weaker()
        told = set()
        for _round in range(3):
            with mock.patch("tools.cosmos_gate_service.strict_profile", return_value=weaker):
                gate.refresh_live_profile(self.REPO, self.path, forge_kind="github", runtime_managed=True, told=told)
        self.assertEqual(self.kinds(), ["needs_approval"])

    def test_an_unchanged_profile_is_left_alone(self):
        before = self.path.stat().st_mtime_ns
        result, _asked = self.refresh(copy.deepcopy(self.live))
        self.assertEqual(result["status"], "same", result)
        self.assertEqual(self.path.stat().st_mtime_ns, before)
        self.events.assert_not_called()

    def test_the_interpreter_of_the_live_profile_is_kept_so_the_hash_never_flips(self):
        _result, asked = self.refresh(copy.deepcopy(self.live))
        self.assertEqual(asked, [self.python])

    def test_without_a_live_interpreter_a_windowless_one_maps_to_its_console_twin(self):
        folder = Path(self.python).parent
        (folder / "pythonw.exe").write_text("", encoding="utf-8")
        bare = {"strict": True, "advisory": [], "budget_seconds": 5400,
                "required": [{"name": "guard", "class": "guard", "always": True, "argv": ["powershell.exe", "-File", "g.ps1"]}]}
        self.install(bare)
        with mock.patch.object(gate.sys, "executable", str(folder / "pythonw.exe")):
            _result, asked = self.refresh(copy.deepcopy(bare))
        self.assertEqual(asked, [self.python])

    def test_other_profiles_forges_and_unmanaged_services_are_never_refreshed(self):
        other = Path(self.python).with_name("elsewhere.json")
        other.write_text(json.dumps(self.live), encoding="utf-8")
        for label, path, kwargs in (("another profile file", other, {}),
                                    ("the local test forge", self.path, {"forge_kind": "local"}),
                                    ("a service outside the managed runtime", self.path, {"runtime_managed": False})):
            with self.subTest(label):
                before = path.read_text(encoding="utf-8")
                options = {"forge_kind": "github", "runtime_managed": True, **kwargs}
                with mock.patch("tools.cosmos_gate_service.strict_profile", side_effect=AssertionError("asked")):
                    result = gate.refresh_live_profile(self.REPO, path, **options)
                self.assertEqual(result["status"], "skipped", result)
                self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_a_service_with_a_vault_never_writes_its_rules(self):
        """Review C1: under an installed vault the rules folder is read-only to the service; the owner installs profiles there."""
        rules = self.home / "vault-rules"
        rules.mkdir()
        in_vault = rules / "profile.json"  # the default --profile under a vault: the path check alone would let it through
        in_vault.write_text(json.dumps(self.live), encoding="utf-8")
        with mock.patch.object(gate, "rules_home", return_value=rules), \
                mock.patch("tools.cosmos_gate_service.strict_profile", side_effect=AssertionError("asked")):
            result = gate.refresh_live_profile(self.REPO, in_vault, forge_kind="github", runtime_managed=True)
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(json.loads(in_vault.read_text(encoding="utf-8")), self.live)

    def test_a_missing_profile_is_left_to_install(self):
        self.path.unlink()
        with mock.patch("tools.cosmos_gate_service.strict_profile", side_effect=AssertionError("asked")):
            result = gate.refresh_live_profile(self.REPO, self.path, forge_kind="github", runtime_managed=True)
        self.assertEqual(result["status"], "skipped", result)

    def test_a_failure_in_the_refresh_never_stops_the_gate(self):
        with mock.patch("tools.cosmos_gate_service.strict_profile", side_effect=RuntimeError("boom")):
            result = gate.refresh_live_profile(self.REPO, self.path, forge_kind="github", runtime_managed=True)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("boom", result["detail"])
        self.assertEqual(self.disk(), self.live)

    def test_a_failure_while_checking_where_the_rules_live_never_stops_the_gate(self):
        """Review I4: the guard used to be evaluated outside the try, so an OSError there dropped the whole judging round."""
        with mock.patch.object(gate, "rules_home", side_effect=OSError("boom")):
            result = gate.refresh_live_profile(self.REPO, self.path, forge_kind="github", runtime_managed=True)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("boom", result["detail"])

    def serve(self, fresh, rounds=1, write_fails=0):
        """Run the real serve loop ``rounds`` times with main's profile ``fresh``; return the exit code, the profiles it judged
        with, the round results it recorded for `cosmos status`, and what it printed."""
        judged, recorded, out = [], [], io.StringIO()
        forge = SimpleNamespace(repo=lambda: self.REPO)
        argv = ["serve", "--forge", "github", "--repo", self.REPO, "--profile", str(self.path),
                "--max-rounds", str(rounds), "--interval-seconds", "0"]
        real_write, failures = gate.fast.write_json_atomic, {"left": write_fails}

        def write(path, data):
            if failures["left"] > 0:
                failures["left"] -= 1
                raise PermissionError("denied")
            return real_write(path, data)

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch("tools.cosmos_gate_runtime.is_runtime", return_value=True))
            stack.enter_context(mock.patch("tools.cosmos_gate_runtime.head_of", return_value="a" * 40))
            stack.enter_context(mock.patch("tools.cosmos_gate_runtime.refresh", return_value="a" * 40))
            stack.enter_context(mock.patch("tools.cosmos_gate_service.claim_pid"))
            stack.enter_context(mock.patch("tools.cosmos_gate_service.record_round", side_effect=recorded.append))
            stack.enter_context(mock.patch("tools.cosmos_gate_service.strict_profile", return_value=fresh))
            stack.enter_context(mock.patch.object(gate, "forge_for", return_value=forge))
            stack.enter_context(mock.patch.object(gate.fast, "write_json_atomic", side_effect=write))
            stack.enter_context(mock.patch.object(gate, "run_once",
                                                  side_effect=lambda _forge, profile, _budget: judged.append(profile) or []))
            stack.enter_context(contextlib.redirect_stdout(out))
            code = gate._main(argv)
        return code, judged, recorded, out.getvalue()

    def test_the_serve_loop_adopts_the_fresh_profile_before_it_judges_with_it(self):
        fresh = self.added()
        code, judged, _recorded, _out = self.serve(fresh)
        self.assertEqual(code, 0)
        self.assertEqual(judged, [fresh], "the round judged with the profile main specifies")
        self.assertEqual(self.disk(), fresh)

    def test_the_serve_loop_judges_nothing_while_an_accepted_profile_is_not_yet_written(self):
        """Review C1-B: a PR judged against a half-moved baseline is refused with a confusing reason and a lesson; the round waits."""
        fresh = self.added()
        _code, judged, recorded, _out = self.serve(fresh, rounds=2, write_fails=1)
        self.assertEqual(judged, [fresh], "round 1 judged nothing; round 2 retried the write and judged with the new profile")
        self.assertIn("profile refresh", recorded[0][0]["error"])
        self.assertEqual(self.disk(), fresh)

    def test_a_pending_refusal_shows_in_every_rounds_status_but_is_printed_once(self):
        """Review I2 and I4: the owner sees the pending profile in `cosmos status`, and serve.log is not filled every five minutes."""
        _code, judged, recorded, out = self.serve(self.weaker(), rounds=2)
        self.assertEqual(judged, [self.live, self.live], "the approved profile keeps judging")
        for results in recorded:
            self.assertTrue(any(r.get("skipped") and "profile refresh owner_needed" in str(r.get("error")) for r in results),
                            results)
        self.assertEqual(out.count('"profile_refresh"'), 1)


class EventsIsolationTests(LocalGate):
    """X-031: gate tests write their judged/merged/needs_approval/skipped rows to a throwaway events file, never to the
    owner's real ~/.cosmos/events.jsonl. The "would leak" case is demonstrated against a FAKE home (Path.home is patched),
    so this regression test itself never writes to the real log."""

    @staticmethod
    def _stat(path: Path):
        """(exists, size, mtime_ns, bytes) of a file: content AND metadata, so an append is detected even on a coarse clock."""
        if not path.is_file():
            return (False, 0, 0, b"")
        st = path.stat()
        return (True, st.st_size, st.st_mtime_ns, path.read_bytes())

    @staticmethod
    def _fake_home():
        return Path(tempfile.mkdtemp(prefix="cosmos-x031-fake-home-"))

    def test_a_real_gate_round_writes_events_only_to_the_temp_file(self):
        real = Path.home() / ".cosmos" / "events.jsonl"  # capture BEFORE any Path.home patch
        before = self._stat(real)
        # a gate-ignore PR makes run_once call note_skip -> cosmos_events.record("skipped", ...)
        self.open_pr(730, "pr/x031-skip", {"docs/x031.txt": "x\n"}, labels=["gate-ignore"])
        self.round()
        rows = [json.loads(line) for line in (self.temp / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(any(r.get("kind") == "skipped" and r.get("pr") == 730 for r in rows), rows)
        self.assertEqual(Path(os.environ["COSMOS_EVENTS_FILE"]).resolve(), (self.temp / "events.jsonl").resolve())
        self.assertNotEqual(Path(os.environ["COSMOS_EVENTS_FILE"]).resolve(), real.resolve())
        self.assertEqual(self._stat(real), before, "the real events log was modified by a gate round")

    def test_without_the_events_env_a_gate_record_leaks_into_the_home_log(self):
        """The bug's mechanism: with COSMOS_GATE_HOME patched but COSMOS_EVENTS_FILE empty, events_file() falls back to
        Path.home()/.cosmos/events.jsonl. Demonstrated on a fake home so the owner's log is untouched."""
        owner_home = self._fake_home()
        self.addCleanup(shutil.rmtree, owner_home, True)
        fake = owner_home / ".cosmos" / "events.jsonl"
        fake.parent.mkdir(parents=True)
        fake.write_text("", encoding="utf-8")
        real = Path.home() / ".cosmos" / "events.jsonl"
        real_before = self._stat(real)
        with mock.patch.object(Path, "home", return_value=owner_home), \
                mock.patch.dict(os.environ, {"COSMOS_EVENTS_FILE": ""}):
            # an empty COSMOS_EVENTS_FILE is exactly how events_file() treats an unset variable
            gate._record_events(731, {"sha": "b" * 40, "verdict": gate.FAILURE, "reasons": []})
            leaked = [json.loads(x) for x in fake.read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertTrue(any(r["kind"] == "judged" and r["pr"] == 731 for r in leaked), leaked)
        self.assertTrue(any(r["kind"] == "refused" and r["pr"] == 731 for r in leaked), leaked)
        self.assertEqual(self._stat(real), real_before, "the fake-home demonstration touched the real log")

    def test_the_helper_and_the_demo_both_isolate_the_events_file(self):
        """The fix: isolated_gate_env() points both variables into the throwaway root, so the same gate record cannot land
        in the (fake) home log. g_gate_run.py's own env contract is checked statically: running that demo end-to-end here
        would be a heavyweight demo while the gate is judging."""
        env = isolated_gate_env(self.temp / "gate-home", events=self.temp / "events.jsonl")
        self.assertEqual(env["COSMOS_GATE_HOME"], str(self.temp / "gate-home"))
        self.assertEqual(env["COSMOS_EVENTS_FILE"], str(self.temp / "events.jsonl"))
        owner_home = self._fake_home()
        self.addCleanup(shutil.rmtree, owner_home, True)
        fake = owner_home / ".cosmos" / "events.jsonl"
        fake.parent.mkdir(parents=True)
        fake.write_text("", encoding="utf-8")
        real = Path.home() / ".cosmos" / "events.jsonl"
        real_before = self._stat(real)
        with mock.patch.object(Path, "home", return_value=owner_home), mock.patch.dict(os.environ, env):
            gate._record_events(732, {"sha": "c" * 40, "verdict": gate.FAILURE, "reasons": []})
            self.assertEqual(fake.read_text(encoding="utf-8"), "", "the isolated gate record wrote to the home log")
            rows = [json.loads(x) for x in (self.temp / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertTrue(any(r["kind"] == "judged" and r["pr"] == 732 for r in rows), rows)
        self.assertEqual(self._stat(real), real_before)
        demo = (Path(__file__).resolve().parents[2] / "scripts" / "demo" / "g_gate_run.py").read_text(encoding="utf-8")
        self.assertIn('os.environ["COSMOS_GATE_HOME"] = str(W / "gate-home")', demo)
        self.assertIn('os.environ["COSMOS_EVENTS_FILE"] = str(W / "events.jsonl")', demo)

    def test_a_real_gate_demo_leaves_the_real_events_log_byte_identical(self):
        """X-031 residual proof: run the gate's own round over a real throwaway git repo (LocalGate — the smallest real
        gate demo that reaches ``cosmos_events.record``; the full scripts/demo/g_gate_run.py took >10 minutes when measured
        here, so it is not run inside a unit test) and compare the owner's REAL events log byte-for-byte before/after.
        The rows really are written — to the throwaway file that ``isolated_gate_env`` puts in COSMOS_EVENTS_FILE."""
        real = Path.home() / ".cosmos" / "events.jsonl"  # capture before any patch
        before = real.read_bytes() if real.is_file() else None
        self.open_pr(733, "pr/x031-residual", {"docs/x031.txt": "x\n"}, labels=["gate-ignore"])
        self.round()  # a gate-ignore PR makes run_once call note_skip -> cosmos_events.record("skipped", ...)
        after = real.read_bytes() if real.is_file() else None
        self.assertEqual(after, before, "a real gate round changed the owner's real ~/.cosmos/events.jsonl")
        rows = [json.loads(line) for line in (self.temp / "events.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()]
        self.assertTrue(any(r.get("kind") == "skipped" and r.get("pr") == 733 for r in rows), rows)
        self.assertNotEqual(str(real.resolve()), str((self.temp / "events.jsonl").resolve()))

    def test_home_guard_is_a_trust_path_and_seeded_in_gate_demo(self):
        """X-003/X-008: tools/cosmos_home_guard.py is protected by TRUST_PREFIXES and copied into g_gate_run's runtime."""
        from scripts.demo import g_gate_run
        self.assertTrue(gate.is_trust_path("tools/cosmos_home_guard.py"))
        self.assertIn("cosmos_home_guard.py", g_gate_run._SEED_TOOL_GLOBS)
        dst = self.temp / "seeded-tools"
        g_gate_run._copy_seed_tools(Path(gate.__file__).resolve().parent, dst)
        self.assertTrue((dst / "cosmos_home_guard.py").is_file())


if __name__ == "__main__":
    unittest.main()
