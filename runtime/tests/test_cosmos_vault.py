"""F-009 (Cosmos Vault): the accepted-profile baseline. Each non-weakening acceptance advances a monotonic chain, written
atomically, in state the trusted service can advance; a newer owner approval runs a weaker profile but never lowers the
stored link; a decision is always judged against the baseline read under the lock, so an interleaved writer's stronger link
is never overwritten. Temp rules homes only; nothing touches the operator's gate state."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from runtime.tests.gate_local_support import isolated_gate_env
from tools import cosmos_gate as gate
from tools import cosmos_proc as subprocess
from tools import cosmos_vault as vault
from tools import cosmos_gate_profile as profile_rules
from tools import cosmos_vault_worker as worker
from tools import cosmos_vault_install as installation
from tools import cosmos_vault_service as service
from tools import cosmos_vault_bundle as bundler
from tools import cosmos_gate_service as gate_service

BASE = {
    "strict": True,
    "required": [
        {"name": "compile", "class": "compile", "always": True, "argv": ["python.exe", "-m", "compileall", "-q", "tools"]},
        {"name": "test:x", "class": "test", "module": "runtime/tests/x.py", "when_changed": ["tools/cosmos_gate"],
         "argv": ["python.exe", "-m", "unittest", "runtime.tests.x"]},
        {"name": "demo:m2", "class": "demo", "always": True, "argv": ["powershell.exe", "-File", "scripts/demo/m2.ps1"]},
    ],
    "advisory": [],
    "holdout": {"cases_file": "C:/home/holdout/cases.json"},
    "real_projects": [],
    "budget_seconds": 5400,
}


def changed(fn):
    doc = copy.deepcopy(BASE)
    fn(doc)
    return doc


A = copy.deepcopy(BASE)
A_PLUS = changed(lambda d: d["required"].append({"name": "new", "always": True, "argv": ["x"]}))
OTHER_PLUS = changed(lambda d: d["required"].append({"name": "other", "always": True, "argv": ["y"]}))
CUT = changed(lambda d: d.__setitem__("budget_seconds", 60))



def relaxed(*steps: dict) -> dict:
    """A profile the gate's own ``profile_problems`` accepts: strict off, so the mandatory-demo and guard rules that only
    a real repository's profile carries do not refuse it before the acceptance is ever reached."""
    doc = copy.deepcopy(BASE)
    doc["strict"] = False
    for step in steps:
        doc["required"].append(step)
    return doc

# the profiles the GATE's own entry points (profile_stage, try_auto_approve) judge: profile_problems must accept them,
# because an invalid profile is now refused before the acceptance decision ever runs (R03)
GATE_A = relaxed()
GATE_A_PLUS = relaxed({"name": "new", "always": True, "argv": ["x"]})
GATE_CUT = relaxed()
GATE_CUT["budget_seconds"] = 60


SOFT = relaxed()
SOFT_PLUS = relaxed({"name": "new", "always": True, "argv": ["x"]})


class RulesHomeCase(unittest.TestCase):
    """A temp rules home with the host's accepted-home override cleared, so the chain lives beside the rules."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vault-baseline-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "rules"
        self.root.mkdir()
        for name in ("COSMOS_VAULT_ACCEPTED_HOME",):
            patch = mock.patch.dict(os.environ, {name: ""})
            patch.start()
            self.addCleanup(patch.stop)

    def accept(self, profile, **kw):
        return vault.acceptance(self.root, profile, **kw)

    def stored(self):
        return vault.read_baseline(self.root)


class GateRulesHomeCase(RulesHomeCase):
    """A temp rules home that is ALSO the gate's: the gate resolves the same records the vault transaction writes, so a
    test can drive the owner's approval and the service's acceptance through the real entry points."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, isolated_gate_env(self.root, COSMOS_VAULT_HOME=""))
        patch.start()
        self.addCleanup(patch.stop)


class ProfileIdentityTests(RulesHomeCase):
    def test_the_vault_hash_is_the_gate_s_hash(self):
        self.assertEqual(vault.profile_sha256(A), gate.profile_hash(A))

    def test_a_missing_baseline_is_none_not_an_error(self):
        self.assertIsNone(self.stored())

    def test_an_edited_baseline_is_refused(self):
        self.accept(A, approved_by="owner", approved_content=A)
        path = vault.baseline_path(self.root)
        record = json.loads(path.read_text(encoding="utf-8"))
        record["accepted"]["budget_seconds"] = 10  # the content is edited, the sha256 is not
        path.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(vault.BaselineError):
            self.stored()

    def test_a_truncated_baseline_is_an_error_not_an_empty_baseline(self):
        self.accept(A, approved_by="owner", approved_content=A)
        vault.baseline_path(self.root).write_text("{", encoding="utf-8")
        with self.assertRaises(vault.BaselineError):
            self.stored()
        with self.assertRaises(vault.BaselineError):
            self.accept(A_PLUS)


class AdvanceTests(RulesHomeCase):
    def test_the_first_acceptance_needs_the_owner(self):
        decision = self.accept(A)
        self.assertFalse(decision["accepted"])
        self.assertIn("no profile was ever approved", decision["detail"])
        self.assertIsNone(self.stored())

    def test_the_owner_content_seeds_the_chain(self):
        decision = self.accept(A, approved_by="owner", approved_content=A)
        self.assertTrue(decision["accepted"] and decision["advanced"])
        stored = self.stored()
        self.assertEqual(stored["chain"], 1)
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(A))
        self.assertEqual(stored["floor_sha256"], vault.profile_sha256(A))  # the owner's content was the floor

    def test_each_acceptance_advances_the_chain(self):
        self.accept(A, approved_by="owner", approved_content=A)
        decision = self.accept(A_PLUS)
        self.assertTrue(decision["accepted"] and decision["advanced"])
        stored = self.stored()
        self.assertEqual(stored["chain"], 2)
        self.assertEqual(stored["previous_sha256"], vault.profile_sha256(A))
        self.assertEqual(stored["diff"]["added"], ["new"])
        self.assertFalse(list(vault.accepted_home(self.root).glob("*.tmp")), "an atomic write left a temp file behind")

    def test_re_accepting_the_accepted_profile_is_idempotent(self):
        self.accept(A, approved_by="owner", approved_content=A)
        decision = self.accept(A, approved_by="owner", approved_content=A)
        self.assertTrue(decision["accepted"] and not decision["advanced"])
        self.assertEqual(self.stored()["chain"], 1)

    def test_an_owner_approval_without_content_records_the_first_link(self):
        """The owner's first approval records the approval AND writes the accepted baseline (R03): before the fix the same
        call reported acceptance with nothing stored, so the next profile was judged against no floor at all and the
        chain started one link late. ``advanced_by`` the owner is the first link, and it is the floor the next profile
        is compared with."""
        decision = self.accept(A, approved_by="owner")
        self.assertTrue(decision["accepted"] and decision["advanced"], decision["detail"])
        stored = self.stored()
        self.assertEqual(stored["chain"], 1)
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(A))
        self.assertEqual(stored["floor_sha256"], vault.profile_sha256(A))
        self.assertEqual(stored["by"], "owner")
        later = self.accept(A_PLUS)  # judged against the link the owner's first approval wrote
        self.assertTrue(later["accepted"] and later["advanced"], later["detail"])
        self.assertEqual(self.stored()["chain"], 2)
        self.assertEqual(later["floor_sha256"], vault.profile_sha256(A))

    def test_a_weakening_is_refused_and_the_baseline_does_not_move(self):
        self.accept(A, approved_by="owner", approved_content=A)
        decision = self.accept(CUT)
        self.assertFalse(decision["accepted"])
        self.assertIn("budget was cut", decision["findings"][0])
        self.assertTrue(decision["alternatives"][0])
        stored = self.stored()
        self.assertEqual(stored["chain"], 1)
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(A))

    def test_the_comparison_is_against_the_last_accepted_not_the_owner_record(self):
        """The monotonicity the old approvals-only baseline lost: C weaker than the accepted A+ but not weaker than the
        owner's A is refused, because A+ is what the service accepted last."""
        self.accept(A, approved_by="owner", approved_content=A)
        self.accept(A_PLUS)
        decision = self.accept(OTHER_PLUS)  # not weaker than A, weaker than A+ (it drops "new")
        self.assertFalse(decision["accepted"])
        self.assertIn("new", decision["findings"][0])

    def test_a_newer_owner_approval_never_lowers_the_accepted_baseline(self):
        """Bounded A -> A+ -> newer-owner-A: the owner's re-approval of A runs it as an override and the stored link stays
        A+; without that explicit approval the same profile is refused, so the floor did not reset to A."""
        self.accept(A, approved_by="owner", approved_content=A)
        self.accept(A_PLUS)
        override = self.accept(A, approved_by="owner", approved_content=A)
        self.assertTrue(override["accepted"] and override["owner_override"] and not override["advanced"])
        stored = self.stored()
        self.assertEqual(stored["chain"], 2)
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(A_PLUS))
        auto = self.accept(A)  # the same weaker profile, but now without the owner's explicit approval
        self.assertFalse(auto["accepted"])
        self.assertEqual(self.stored()["accepted_sha256"], vault.profile_sha256(A_PLUS))

    def test_an_interleaved_writer_is_judged_against_the_fresh_link(self):
        """A decision that reached the lock before a stronger writer advanced it must still be judged against the fresh link
        read under the lock: the stale floor never overwrites a stronger stored one. Ordering is established with Events —
        the newcomer signals when it asks for the lock, and the stronger advance happens while the lock is held."""
        self.accept(A, approved_by="owner", approved_content=A)
        lock = vault.baseline_path(self.root).with_name("accepted.lock")
        newcomer, outcome = threading.Event(), {}
        real_exclusive = vault._exclusive

        def observed(path):
            newcomer.set()
            return real_exclusive(path)

        def weaker():
            outcome["decision"] = self.accept(OTHER_PLUS)  # weaker than A+, not weaker than A

        held = vault._exclusive(lock)
        held.__enter__()
        thread = threading.Thread(target=weaker)
        self.addCleanup(thread.join, 60)  # the lock handle must be closed before the temp home is removed
        try:
            with mock.patch.object(vault, "_exclusive", observed):
                thread.start()
                self.assertTrue(newcomer.wait(30), "the weaker decision never asked for the lock")
                previous = self.stored()
                self.assertEqual(previous["chain"], 1)
                vault._advance_locked(self.root, previous, A_PLUS, by="interleaved writer", floor=previous["accepted"])
        finally:
            held.__exit__(None, None, None)
        thread.join(timeout=30)
        self.assertFalse(thread.is_alive())
        decision = outcome.get("decision") or {}
        self.assertFalse(decision.get("accepted"), decision)
        self.assertEqual(self.stored()["accepted_sha256"], vault.profile_sha256(A_PLUS))

    def test_concurrent_acceptances_of_one_profile_advance_once(self):
        self.accept(A, approved_by="owner", approved_content=A)
        outcome, failures = {}, []

        def attempt():
            try:
                outcome[threading.get_ident()] = self.accept(A_PLUS)
            except BaseException as exc:  # never lost: a worker exception is a collected failure
                failures.append(exc)

        threads = [threading.Thread(target=attempt) for _ in range(6)]
        for one in threads:
            one.start()
        for one in threads:
            one.join(timeout=60)
        self.assertEqual(failures, [])
        self.assertTrue(all(not one.is_alive() for one in threads), "a worker did not complete")
        self.assertEqual(len(outcome), len(threads))  # every result was collected
        self.assertTrue(all(decision["accepted"] for decision in outcome.values()), outcome)
        self.assertEqual(self.stored()["chain"], 2)

    def test_a_supplied_floor_cannot_reset_a_stored_chain(self):
        """A caller may name the owner's content as the floor to seed an empty chain; with a stored A+ it can never lower
        the link, and the refusal leaves the baseline bytes exactly as they were."""
        self.accept(A, approved_by="owner", approved_content=A)
        self.accept(A_PLUS)
        path = vault.baseline_path(self.root)
        before = path.read_bytes()
        with self.assertRaises(vault.BaselineRefused):
            vault.advance_baseline(self.root, A, by="owner", floor=A)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.stored()["accepted_sha256"], vault.profile_sha256(A_PLUS))

    def test_a_supplied_floor_seeds_an_empty_chain(self):
        record, advanced = vault.advance_baseline(self.root, A, by="owner", floor=A)
        self.assertTrue(advanced)
        self.assertEqual(record["chain"], 1)
        self.assertEqual(record["floor_sha256"], vault.profile_sha256(A))

    def test_automatic_acceptance_leaves_the_owner_approval_records_unchanged(self):
        self.accept(A, approved_by="owner", approved_content=A)
        patch = mock.patch.dict(os.environ, isolated_gate_env(self.root, COSMOS_VAULT_HOME=""))
        patch.start()
        self.addCleanup(patch.stop)
        approvals = gate.approvals_file()
        self.assertEqual(approvals, self.root / vault.APPROVALS)
        approvals.write_text(json.dumps({"profile:repo": {"sha256": "owner-approved-sha"},
                                         "profile_content:repo": A}, indent=1), encoding="utf-8")
        before = approvals.read_bytes()
        accepted, reasons, record = gate.try_auto_approve("repo", A_PLUS)
        self.assertTrue(accepted, reasons)
        self.assertTrue(record["advanced"])
        self.assertEqual(approvals.read_bytes(), before)  # the owner's record is never rewritten by an automatic acceptance
        self.assertEqual(self.stored()["accepted_sha256"], vault.profile_sha256(A_PLUS))

    def test_advance_refuses_a_weaker_profile_and_leaves_the_file_intact(self):
        self.accept(A_PLUS, approved_by="owner", approved_content=A_PLUS)
        before = vault.baseline_path(self.root).read_text(encoding="utf-8")
        with self.assertRaises(vault.BaselineRefused):
            vault.advance_baseline(self.root, CUT, by="cosmos")
        self.assertEqual(vault.baseline_path(self.root).read_text(encoding="utf-8"), before)


class AcceptedHomeTests(unittest.TestCase):
    def test_the_host_override_names_the_accepted_home(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vault-home-")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name) / "data" / "accepted"
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(vault.baseline_path(Path("Z:/elsewhere")), home / "accepted.json")
        decision = vault.acceptance(Path("Z:/elsewhere"), A, approved_by="owner", approved_content=A)
        self.assertTrue(decision["accepted"])
        self.assertTrue((home / "accepted.json").is_file())
        self.assertEqual(vault.read_baseline(Path("Z:/elsewhere"))["chain"], 1)

    def test_a_relative_override_resolves_against_the_protected_root_not_the_cwd(self):
        """The service leaves its working directory unset: a relative accepted-home must never depend on it."""
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vault-home-")
        self.addCleanup(temp.cleanup)
        protected = Path(temp.name) / "bundle"
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": "data/accepted",
                                             "COSMOS_VAULT_PROTECTED_ROOT": str(protected)})
        patch.start()
        self.addCleanup(patch.stop)
        home = vault.accepted_home(Path("Z:/elsewhere"))
        self.assertTrue(home.is_absolute())
        self.assertEqual(home, protected / "data" / "accepted")
        # and without a protected root the rules root anchors it
        patch2 = mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": "data/accepted",
                                              "COSMOS_VAULT_PROTECTED_ROOT": ""})
        patch2.start()
        self.addCleanup(patch2.stop)
        self.assertEqual(vault.accepted_home(Path(temp.name) / "rules"), Path(temp.name) / "rules" / "data" / "accepted")

    def test_the_default_home_sits_beside_the_rules(self):
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": ""})
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(vault.accepted_home(Path("Z:/rules")), Path("Z:/rules") / "baseline")


class ServiceIdentityTests(unittest.TestCase):
    def test_the_installation_names_the_service(self):
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": "S-1-5-80-12345"})
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(vault.service_identity(), "S-1-5-80-12345")

    def test_an_interactive_session_is_never_mistaken_for_the_service(self):
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": ""})
        patch.start()
        self.addCleanup(patch.stop)
        identity = vault.service_identity()
        if os.name == "nt":
            account = vault._acl().process_account() or ""
            self.assertNotIn("NT SERVICE\\", identity or "")  # this session is a plain user, not the service
            self.assertEqual(identity is None, not account.upper().startswith("NT SERVICE\\"))
        else:
            self.assertIsNone(identity)

    def test_the_trusted_host_environment_is_reported_in_one_place(self):
        env = {"COSMOS_VAULT_SERVICE_SID": "S-1-5-80-9", "COSMOS_VAULT_ACCEPTED_HOME": "data/accepted",
               "COSMOS_VAULT_PROTECTED_ROOT": "Z:/bundle", "COSMOS_VAULT_DEPENDENCIES": "Z:/bundle/bin",
               "COSMOS_VAULT_REQUIRED_PROTOCOL": vault.CANDIDATE_EXECUTION_PROTOCOL}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        report = vault.trusted_host_environment(Path("Z:/rules"))
        self.assertEqual(report["service_identity"], "S-1-5-80-9")
        self.assertEqual(report["protected_root"], "Z:/bundle")
        self.assertEqual(report["accepted_home"], str(Path("Z:/bundle") / "data" / "accepted"))
        self.assertEqual(report["dependency_dirs"], ["Z:/bundle/bin"])
        self.assertTrue(report["restricted_required"])
        self.assertEqual(report["names"], list(vault.TRUSTED_HOST_ENVIRONMENT))


class WorkerModuleTests(unittest.TestCase):
    STUB_OK = (
        "from pathlib import Path\n"
        "class CandidateOutputLimit(RuntimeError):\n"
        "    pass\n"
        "def bind_candidate(candidate, project_copy, task, python, workspace, timeout=120, *,\n"
        "                   protected_root, dependency_dirs):\n"
        "    return {'items': [{'ref': 'stub'}]}\n"
        "def run_candidate(command, *, cwd, workspace, python, protected_root, dependency_dirs,\n"
        "                  timeout=120, max_output_bytes=8 * 1024 * 1024):\n"
        "    return None\n"
    )
    STUB_DRIFTED = STUB_OK.replace("*,\n                   protected_root, dependency_dirs):",
                                   "protected_root=None, dependency_dirs=None):")

    def setUp(self):
        vault._worker_cache.clear()
        self.addCleanup(vault._worker_cache.clear)
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vault-worker-")
        self.addCleanup(temp.cleanup)
        self.install = Path(temp.name) / "install"
        self.install.mkdir(parents=True)

    def write_worker(self, text):
        (self.install / "cosmos_vault_worker.py").write_text(text, encoding="utf-8")

    def test_a_missing_worker_is_a_refusal_not_a_fallback(self):
        found = vault.worker_module()
        self.assertIsNone(found["module"])
        self.assertIn("no restricted worker is installed", found["why"])

    def test_the_frozen_contract_loads_from_the_installation(self):
        self.write_worker(self.STUB_OK)
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_INSTALL": str(self.install)})
        patch.start()
        self.addCleanup(patch.stop)
        found = vault.worker_module()
        self.assertIsNotNone(found["module"])
        self.assertEqual(found["module"].bind_candidate("c", "p", "t", "py", "w",
                                                        protected_root=Path("Z:/bundle"),
                                                        dependency_dirs=[])["items"][0]["ref"], "stub")

    def test_a_drifted_worker_is_refused(self):
        self.write_worker(self.STUB_DRIFTED)  # protected_root/dependency_dirs are no longer keyword-only
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_INSTALL": str(self.install)})
        patch.start()
        self.addCleanup(patch.stop)
        found = vault.worker_module()
        self.assertIsNone(found["module"])
        self.assertIn("does not match the frozen contract", found["why"])


class RestrictedWorkerTests(unittest.TestCase):
    def _captured_command(self, root, launch, **options):
        runtime, world = root / "runtime", root / "world"
        runtime.mkdir(); world.mkdir()
        executable = runtime / "python.exe"
        executable.write_bytes(b"not executed; Win32 boundary mocked")
        with mock.patch.object(worker, "__file__", str(runtime / "worker.py")), \
             mock.patch.object(worker, "_workspace_acl"), mock.patch.object(worker, "_windows"), \
             mock.patch.object(worker, "run_restricted", side_effect=launch):
            return worker.run_candidate([str(executable)], cwd=world, workspace=root, python=executable,
                protected_root=runtime, dependency_dirs=[], **options)

    def test_command_exit_is_os_observed_not_candidate_json(self):
        with tempfile.TemporaryDirectory() as directory:
            def launch(command, cwd, env, sid, timeout):
                (cwd / "stdout.bin").write_bytes(b"full stdout\n")
                (cwd / "stderr.bin").write_bytes(b"full stderr\n")
                (cwd / "exit.json").write_text('{"returncode":0}', encoding="utf-8")
                return 37
            result = self._captured_command(Path(directory), launch)
            self.assertEqual(result.returncode, 37)
            self.assertEqual(result.stdout, "full stdout\n")
            self.assertEqual(result.stderr, "full stderr\n")
            self.assertTrue(Path(result.evidence_dir).is_dir())

    def test_deadline_preserves_bounded_partial_output(self):
        from tools import cosmos_proc as proc
        with tempfile.TemporaryDirectory() as directory:
            def launch(command, cwd, env, sid, timeout):
                (cwd / "stdout.bin").write_bytes(b"before deadline")
                raise TimeoutError("owned job killed")
            with self.assertRaises(proc.TimeoutExpired) as failure:
                self._captured_command(Path(directory), launch, timeout=1)
            self.assertEqual(failure.exception.output, "before deadline")
            self.assertTrue(Path(failure.exception.evidence_dir).is_dir())

    def test_output_overflow_cannot_be_forged_as_a_success(self):
        with tempfile.TemporaryDirectory() as directory:
            def launch(command, cwd, env, sid, timeout):
                (cwd / "stdout.bin").write_bytes(b"x" * 50)
                (cwd / "stderr.bin").write_bytes(b"")
                (cwd / "exit.json").write_text('{"returncode":0,"output_limit":false}', encoding="utf-8")
                return 0
            with self.assertRaises(worker.CandidateOutputLimit) as failure:
                self._captured_command(Path(directory), launch, max_output_bytes=8)
            self.assertEqual(len(failure.exception.result.stdout), 8)

    def test_reparse_capture_is_refused_before_reading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "stdout.bin").write_text("do not read linked content", encoding="utf-8")
            with mock.patch.object(Path, "is_symlink", return_value=True), \
                 mock.patch.object(Path, "open", side_effect=AssertionError("must not read a link target")):
                with self.assertRaisesRegex(RuntimeError, "reparse"):
                    worker._capture_file(root, "stdout.bin", 8)

    def test_runtime_path_does_not_inherit_owner_tools_and_rejects_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "runtime"; bundle.mkdir()
            binary = bundle / "bin"; binary.mkdir()
            with mock.patch.dict(os.environ, {"PATH": "owner-credential-tool-path"}):
                env = worker.runtime_environment(root, bundle, [binary])
            self.assertNotIn("owner-credential-tool-path", env["PATH"])
            self.assertEqual(env["PATH"].split(os.pathsep)[:2], [str(bundle), str(binary)])
            with self.assertRaisesRegex(ValueError, "protected bundle"):
                worker.runtime_environment(root, bundle, [root])

    def test_actual_capture_shim_retains_streams_and_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = {"argv": [sys.executable, "-I", "-B", "-c", "import sys; print('stdout proof'); print('stderr proof',file=sys.stderr); sys.exit(37)"],
                       "cwd": str(root), "max_output_bytes": 4096}
            (root / "execute.json").write_text(json.dumps(request), encoding="utf-8")
            self.assertEqual(worker._exec_candidate(root), 37)
            self.assertEqual((root / "stdout.bin").read_bytes().strip(), b"stdout proof")
            self.assertEqual((root / "stderr.bin").read_bytes().strip(), b"stderr proof")

    def test_actual_capture_shim_output_bound_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = {"argv": [sys.executable, "-I", "-B", "-c", "print('x'*100000)"],
                       "cwd": str(root), "max_output_bytes": 4096}
            (root / "execute.json").write_text(json.dumps(request), encoding="utf-8")
            self.assertEqual(worker._exec_candidate(root), worker.OUTPUT_LIMIT_EXIT)
            self.assertLessEqual(sum((root / name).stat().st_size for name in ("stdout.bin", "stderr.bin")),4096)

    def test_candidate_environment_has_no_owner_credentials_or_homes(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            actual = worker.child_environment(home, {"SystemRoot": r"C:\Windows", "GH_TOKEN": "not-for-child",
                "ANTHROPIC_API_KEY": "not-for-child", "COSMOS_VAULT_HOME": "private",
                "PYTHONPATH": "host", "CODEX_HOME": "owner", "HOME": "owner"})
            for key in ("GH_TOKEN", "ANTHROPIC_API_KEY", "COSMOS_VAULT_HOME", "PYTHONPATH"):
                self.assertNotIn(key, actual)
            self.assertEqual(actual["HOME"], str(home))
            self.assertEqual(actual["CODEX_HOME"], str(home / ".codex"))

    def test_trusted_holdout_protocol_carries_only_input_not_expectations(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            candidate, project = home / "candidate", home / "project"
            candidate.mkdir()
            project.mkdir()
            captured = {}
            def launch(command, cwd, env, job_sid, timeout):
                captured.update(json.loads((cwd / "request.json").read_text(encoding="utf-8")))
                (cwd / "result.json").write_text('{"items": [{"statement": "candidate answer"}]}', encoding="utf-8")
                return 0
            with mock.patch.object(worker, "_windows"), mock.patch.object(worker, "_workspace_acl"), \
                 mock.patch.object(worker, "run_restricted", side_effect=launch):
                answer = worker.bind_candidate(candidate, project, "only this case input", Path(sys.executable), home,
                    protected_root=home, dependency_dirs=[])
            self.assertEqual(set(captured), {"candidate", "project", "task"})
            self.assertEqual(answer["items"][0]["statement"], "candidate answer")

    def test_missing_windows_primitives_never_fall_back(self):
        with mock.patch.object(worker.os, "name", "posix"):
            with self.assertRaisesRegex(RuntimeError, "no unrestricted fallback"):
                worker._windows()

    @unittest.skipUnless(os.name == "nt", "real restricted-token file controls require Windows")
    def test_real_token_cannot_read_private_file_or_change_dacl_but_can_write_job(self):
        import pywintypes
        import win32api
        import win32con
        import win32file
        import win32security as security
        sid = "S-1-5-21-0-0-0-123456789"
        source = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            owner = security.ConvertSidToStringSid(security.GetTokenInformation(source, security.TokenUser)[0])
        finally:
            source.Close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            secret = root / "private-expectation.txt"
            secret.write_text("private expected answer", encoding="utf-8")
            descriptor = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
                f"D:P(A;;FA;;;{owner})(A;;FA;;;SY)(A;;FA;;;BA)(A;;RC;;;OW)", 1)
            security.SetNamedSecurityInfo(str(secret), security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, descriptor.GetSecurityDescriptorDacl(), None)
            job = root / "job"
            job.mkdir()
            worker._workspace_acl(job, sid)
            self.assertEqual(secret.read_text(encoding="utf-8"), "private expected answer")
            token = worker.restricted_token(sid)
            try:
                security.ImpersonateLoggedOnUser(token)
                try:
                    with self.assertRaises(PermissionError):
                        secret.read_text(encoding="utf-8")
                    for access in (win32con.GENERIC_WRITE, win32con.WRITE_DAC, win32con.WRITE_OWNER):
                        with self.assertRaises(pywintypes.error) as denied:
                            win32file.CreateFile(str(secret), access, 7, None, win32con.OPEN_EXISTING, 0, None)
                        self.assertEqual(denied.exception.winerror, 5)
                    (job / "answer.json").write_text('{"items":[]}', encoding="utf-8")
                finally:
                    security.RevertToSelf()
            finally:
                token.Close()
            self.assertEqual(secret.read_text(encoding="utf-8"), "private expected answer")
            self.assertEqual((job / "answer.json").read_text(encoding="utf-8"), '{"items":[]}')


class ProtectedServiceTests(unittest.TestCase):
    def test_builder_copies_stdlib_without_owner_site_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "python"
            (source / "Lib/site-packages").mkdir(parents=True)
            (source / "Lib/os.py").write_text("# stdlib fixture", encoding="utf-8")
            (source / "Lib/site-packages/owner.py").write_text("# must not copy", encoding="utf-8")
            (source / "python.exe").write_bytes(b"not executed")
            bundler._copy_tree(source, root / "bundle", python=True)
            self.assertTrue((root / "bundle/Lib/os.py").is_file())
            self.assertFalse((root / "bundle/Lib/site-packages").exists())

    def test_bundle_environment_never_exports_owner_credentials(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ,
            {"OPENAI_API_KEY":"private-sentinel","GH_TOKEN":"private-sentinel","PYTHONPATH":"owner-module-path"}):
            env = bundler._environment(Path(directory) / "home")
            self.assertNotIn("private-sentinel", repr(env))
            self.assertNotIn("PYTHONPATH", env)
            self.assertEqual(env["PIP_CONFIG_FILE"], os.devnull)

    @unittest.skipUnless(os.name == "nt", "Windows elevation guard")
    def test_bundle_preparation_refuses_elevation_before_copying(self):
        import win32security
        with mock.patch.object(win32security, "GetTokenInformation", return_value=1), \
             mock.patch.object(bundler, "_copy_tree") as copying:
            with self.assertRaisesRegex(RuntimeError, "without elevation"):
                bundler.build(Path("unused"),Path("unused"),Path("unused"),[],Path("unused"),Path("unused"),[])
            copying.assert_not_called()

    def test_service_dependency_path_cannot_escape_protected_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(RuntimeError, "protected runtime bundle"):
                service.service_environment({"runtime_root":str(root / "runtime"),"data_root":str(root / "data"),
                                             "dependency_dirs":[str(root / "owner-tools")]})

    @unittest.skipUnless(os.name == "nt", "Windows bundle/owner packet")
    def test_offline_builder_outputs_pinned_final_action_without_installing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python_source, git_source, gh_source = root / "python", root / "git", root / "gh"
            (python_source / "Lib").mkdir(parents=True)
            (python_source / "python.exe").write_bytes(b"synthetic; never executed")
            (python_source / "Lib/os.py").write_text("# stdlib", encoding="utf-8")
            (git_source / "cmd").mkdir(parents=True)
            (git_source / "bin").mkdir()
            (git_source / "cmd/git.exe").write_bytes(b"synthetic; never executed")
            gh_source.mkdir()
            (gh_source / "gh.exe").write_bytes(b"synthetic; never executed")
            wheel = root / "cosmos.whl"
            wheel.write_bytes(b"synthetic wheel; pip mocked")
            wheels = [wheel]
            for name in ("pip-1-py3-none-any.whl", "setuptools-1-py3-none-any.whl", "wheel-1-py3-none-any.whl",
                         "psutil-7.2.2-cp37-abi3-win_amd64.whl"):
                backend = root / name
                backend.write_bytes(b"synthetic backend; pip mocked")
                wheels.append(backend)
            output = root / "prepared"
            commands = []
            def command(argv, env, cwd):
                commands.append([str(arg) for arg in argv])
                if "install" in argv:
                    package = output / "bundle/Lib/site-packages/tools"
                    package.mkdir(parents=True)
                    for name in ("cosmos_vault_service.py", "cosmos_gate.py", "cosmos_vault_worker.py", "cosmos_vault_install.py"):
                        (package / name).write_text("# synthetic; never executed", encoding="utf-8")
                    (output / "bundle/Scripts/cosmos.exe").write_bytes(b"unsafe relocated launcher fixture")
                if "-c" in argv:
                    return json.dumps({"python":str(output / "bundle/python.exe"),"origins":[]})
                return ""
            with mock.patch.object(bundler, "_non_elevated"), mock.patch.object(bundler, "_command", side_effect=command):
                report = bundler.build(python_source, git_source, gh_source, wheels, output,
                    Path(r"C:\Program Files\Cosmos"), ["--forge","github"])
            self.assertFalse(report["installed"])
            self.assertFalse(report["service_started"])
            # F-015: build() returns the inventory it already walked, and persists it in the evidence for the demo to reuse.
            self.assertIsInstance(report["files"], dict)
            self.assertTrue(report["files"])
            self.assertEqual(report["files"],
                             json.loads((output / "build-evidence.json").read_text(encoding="utf-8"))["files"])
            self.assertFalse((output / "bundle/Scripts/cosmos.exe").exists())
            install = next(args for args in commands if "install" in args)
            self.assertIn("--no-index", install)
            self.assertIn("--ignore-installed", install)
            self.assertNotIn("--force-reinstall", install)
            packet = output / "owner-packet"
            spec = json.loads((packet / "installation-plan.json").read_bytes())
            self.assertEqual(spec["bundle"], r"C:\Program Files\Cosmos\staging")
            script = (packet / "OWNER-FINAL-ACTION.ps1.txt").read_text(encoding="utf-8")
            self.assertIn(__import__("hashlib").sha256((packet / "bundle-files.json").read_bytes()).hexdigest(), script)
            self.assertIn("GetAccessRules", script)
            self.assertIn("no service was started", script)
            self.assertNotIn("Start-Service", script)

    def _bundle(self, root):
        for name in ("python.exe", "Lib/os.py", "Lib/site-packages/tools/cosmos_vault_service.py",
                     "Lib/site-packages/tools/cosmos_gate.py", "Lib/site-packages/tools/cosmos_vault_worker.py",
                     "Lib/site-packages/tools/cosmos_vault_install.py"):
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"synthetic fixture; never executed")
        files = installation.inventory(root)
        digest = __import__("hashlib").sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return digest

    def test_plan_is_read_only_and_requires_exact_reviewed_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "staged"
            bundle.mkdir()
            digest = self._bundle(bundle)
            spec = installation.plan(bundle, root / "installed", root / "private", digest, ["--forge", "github"])
            self.assertFalse((root / "installed").exists())
            self.assertEqual(spec["tree_sha256"], digest)
            (bundle / "python.exe").write_bytes(b"changed after owner review")
            with self.assertRaisesRegex(ValueError, "owner-reviewed digest"):
                installation.plan(bundle, root / "installed", root / "private", digest, [])

    def test_installed_tree_verification_rejects_extra_import_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._bundle(root)
            spec = {"files": installation.inventory(root)}
            encoded = json.dumps(spec, indent=2).encode("utf-8")
            (root / "service.json").write_bytes(encoded)
            (root / "cosmos-install.json").write_bytes(encoded)
            installation._verify_tree(root, spec)
            (root / "Lib/site-packages/agent.py").write_text("pass", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "complete owner-reviewed tree"):
                installation._verify_tree(root, spec)

    @unittest.skipUnless(os.name == "nt", "Windows elevation prerequisite")
    def test_unprivileged_apply_refuses_before_service_or_filesystem_mutation(self):
        import win32security
        import win32service
        with mock.patch.object(win32security, "GetTokenInformation", return_value=0), \
             mock.patch.object(win32service, "OpenSCManager") as service_api, \
             mock.patch.object(installation.shutil, "copytree") as copying:
            with self.assertRaisesRegex(RuntimeError, "elevated terminal"):
                installation.apply({})
            service_api.assert_not_called()
            copying.assert_not_called()

    def test_dependency_dirs_outside_the_runtime_root_are_refused(self):
        """A dependency_dirs entry resolving outside runtime_root is refused before any installation work."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "runtime"
            outside = root / "outside" / "escape"
            with self.assertRaisesRegex(ValueError, "dependency_dirs.*runtime root"):
                installation.checked_dependency_dirs({"runtime_root": str(runtime),
                                                       "dependency_dirs": [str(outside)]})
            inside = installation.checked_dependency_dirs({"runtime_root": str(runtime),
                                                            "dependency_dirs": [str(runtime / "Scripts")]})
            self.assertEqual(inside, [(runtime / "Scripts").resolve()])

    def test_apply_creates_and_seals_declared_dependency_dirs_including_empty_scripts(self):
        import win32file
        import win32security as security
        import win32service as scm
        from contextlib import ExitStack
        with tempfile.TemporaryDirectory() as directory, ExitStack() as patches:
            root = Path(directory)
            bundle = root / "staging"
            bundle.mkdir()
            (bundle / "Scripts").mkdir(exist_ok=True)
            digest = self._bundle(bundle)
            spec = installation.plan(bundle, root / "runtime", root / "private", digest, ["--forge", "github"])
            self.assertIn(str(root / "runtime" / "Scripts"), spec["dependency_dirs"])
            fake_sid = security.ConvertStringSidToSid("S-1-5-80-1-2-3-4-5")
            patches.enter_context(mock.patch.object(security, "GetTokenInformation", return_value=1))
            patches.enter_context(mock.patch.object(security, "LookupAccountName", return_value=(fake_sid, "NT SERVICE", 5)))
            patches.enter_context(mock.patch.object(scm, "OpenSCManager", return_value="manager"))
            patches.enter_context(mock.patch.object(scm, "CreateService", return_value="service"))
            patches.enter_context(mock.patch.object(scm, "CloseServiceHandle"))
            patches.enter_context(mock.patch.object(scm, "SetServiceObjectSecurity"))
            patches.enter_context(mock.patch.object(win32file, "CreateDirectory", side_effect=lambda name, attrs: Path(name).mkdir()))
            patches.enter_context(mock.patch.object(installation, "_bootstrap"))
            patches.enter_context(mock.patch.object(installation, "_protected_chain"))
            protected_calls = []
            patches.enter_context(mock.patch.object(installation, "_protect", side_effect=lambda path, role, sid: protected_calls.append((Path(path), role, sid))))
            patches.enter_context(mock.patch.object(installation, "_verify_role"))
            patches.enter_context(mock.patch.object(installation, "_verify_service"))
            result = installation.apply(spec)
            self.assertTrue(result["installed"])
            scripts_dir = root / "runtime" / "Scripts"
            self.assertTrue(scripts_dir.is_dir(), "runtime/Scripts must exist as a directory after install")
            for dep in spec["dependency_dirs"]:
                self.assertTrue(Path(dep).is_dir(), f"dependency dir {dep} must exist after install")
            protected_paths = {p for p, role, sid in protected_calls}
            self.assertIn(scripts_dir, protected_paths)
            scripts_roles = [role for p, role, sid in protected_calls if p == scripts_dir]
            self.assertEqual(scripts_roles, ["runtime"])

    def test_apply_creates_demand_service_and_distinct_stores_without_starting_it(self):
        import win32file
        import win32security as security
        import win32service as scm
        from contextlib import ExitStack
        with tempfile.TemporaryDirectory() as directory, ExitStack() as patches:
            root = Path(directory)
            bundle = root / "staging"
            bundle.mkdir()
            digest = self._bundle(bundle)
            spec = installation.plan(bundle, root / "runtime", root / "private", digest, ["--forge", "github"])
            fake_sid = security.ConvertStringSidToSid("S-1-5-80-1-2-3-4-5")
            patches.enter_context(mock.patch.object(security, "GetTokenInformation", return_value=1))
            patches.enter_context(mock.patch.object(security, "LookupAccountName", return_value=(fake_sid, "NT SERVICE", 5)))
            manager = patches.enter_context(mock.patch.object(scm, "OpenSCManager", return_value="manager"))
            create = patches.enter_context(mock.patch.object(scm, "CreateService", return_value="service"))
            patches.enter_context(mock.patch.object(scm, "CloseServiceHandle"))
            patches.enter_context(mock.patch.object(scm, "SetServiceObjectSecurity"))
            start = patches.enter_context(mock.patch.object(scm, "StartService"))
            patches.enter_context(mock.patch.object(win32file, "CreateDirectory", side_effect=lambda name, attrs: Path(name).mkdir()))
            patches.enter_context(mock.patch.object(installation, "_bootstrap"))
            patches.enter_context(mock.patch.object(installation, "_protected_chain"))
            protections = patches.enter_context(mock.patch.object(installation, "_protect"))
            patches.enter_context(mock.patch.object(installation, "_verify_role"))
            patches.enter_context(mock.patch.object(installation, "_verify_service"))
            result = installation.apply(spec)
            self.assertTrue(result["installed"])
            self.assertFalse(result["started"])
            self.assertEqual(create.call_args.args[5], scm.SERVICE_DEMAND_START)
            self.assertIn("NT SERVICE\\CosmosGateVault", create.call_args.args)
            start.assert_not_called()
            roles = {call.args[1] for call in protections.call_args_list}
            self.assertEqual(roles, set(installation.ROLE_ACCESS))
            self.assertTrue((root / "private/accepted").is_dir())
            self.assertTrue((root / "private/rules").is_dir())
            again = installation.apply(spec)
            self.assertTrue(again["unchanged"])
            self.assertEqual(create.call_count, 1)
            self.assertEqual(manager.call_count, 1)

    def test_service_refuses_an_unwired_dispatcher_and_an_escaping_import_path(self):
        from tools import cosmos_gate, cosmos_gate_holdout
        root = Path(__file__).resolve().parents[2]
        with mock.patch.object(service.sys, "executable", str(Path(__file__).resolve())), \
             mock.patch.object(service.sys, "base_prefix", str(Path(__file__).resolve().parents[2])), \
             mock.patch.object(service.sys, "path", [str(root)]), \
             mock.patch.object(cosmos_gate, "CANDIDATE_EXECUTION_PROTOCOL", None):
            with self.assertRaisesRegex(RuntimeError, "has not wired restricted candidate execution"):
                service.validate_runtime(root)
        # this build carries the marker on both dispatchers: the wiring it names is in the code
        self.assertEqual(cosmos_gate.CANDIDATE_EXECUTION_PROTOCOL, service.PROTOCOL)
        self.assertEqual(cosmos_gate_holdout.CANDIDATE_EXECUTION_PROTOCOL, service.PROTOCOL)
        with mock.patch.object(service.sys, "executable", str(Path(__file__).resolve())), \
             mock.patch.object(service.sys, "base_prefix", str(Path(__file__).resolve().parents[2])), \
             mock.patch.object(service.sys, "path", [str(root), str(Path(tempfile.gettempdir()))]):
            with self.assertRaisesRegex(RuntimeError, "import path escapes"):
                service.validate_runtime(root)

    def test_grant_parent_metadata_preserves_protected_dacl_grants_non_inheritable_0x120080_and_refuses_junctions(self):
        import _winapi, win32api, win32con, win32security as security
        service_sid = "S-1-5-80-1-2-3-4-5"
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            user_sid = security.ConvertSidToStringSid(security.GetTokenInformation(token, security.TokenUser)[0])
        finally:
            token.Close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = root / "cosmos-parent"
            parent.mkdir()
            sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
                f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{user_sid})", 1)
            security.SetNamedSecurityInfo(
                str(parent), security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, sd.GetSecurityDescriptorDacl(), None)
            installation._grant_parent_metadata(parent, service_sid)
            after = security.GetNamedSecurityInfo(str(parent), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
            self.assertTrue(after.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED)
            dacl = after.GetSecurityDescriptorDacl()
            entries = [(dacl.GetAce(i)[0], dacl.GetAce(i)[1], security.ConvertSidToStringSid(dacl.GetAce(i)[2]))
                       for i in range(dacl.GetAceCount())]
            svc_entries = [entry for entry in entries if entry[2] == service_sid]
            self.assertEqual(len(svc_entries), 1)
            self.assertEqual(svc_entries[0][0][1] & (0x1 | 0x2), 0)  # no OBJECT_INHERIT / CONTAINER_INHERIT
            self.assertEqual(svc_entries[0][1], 0x120080)
            self.assertFalse(any(entry[2] == "S-1-5-32-545" for entry in entries))
            ace_count_before = dacl.GetAceCount()
            installation._grant_parent_metadata(parent, service_sid)
            again = security.GetNamedSecurityInfo(str(parent), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
            self.assertEqual(again.GetSecurityDescriptorDacl().GetAceCount(), ace_count_before)
            junction = root / "cosmos-junction"
            _winapi.CreateJunction(str(parent), str(junction))
            with self.assertRaisesRegex(RuntimeError, "symlink or junction"):
                installation._grant_parent_metadata(junction, service_sid)

    def test_owner_approvals_and_service_baseline_have_distinct_authority(self):
        self.assertEqual(installation.ROLE_ACCESS["rules"], {"owner": "full", "gate": "read", "agent": "none"})
        self.assertEqual(installation.ROLE_ACCESS["accepted"], {"owner": "full", "gate": "full", "agent": "none"})
        private = installation.acl_text("rules", "S-1-5-80-1-2-3-4-5")
        self.assertNotIn(";;;BU)", private)
        self.assertIn(";;;OW)", private)
        self.assertIn("FRFX;;;S-1-5-80-1-2-3-4-5", private)

    def _installation(self, root: Path) -> dict:
        runtime, data = root / "runtime", root / "data"
        (runtime / "Lib" / "site-packages" / "tools").mkdir(parents=True)
        (runtime / "Lib" / "site-packages" / "tools" / "cosmos_vault_worker.py").write_text("# reviewed worker\n")
        (runtime / "python.exe").write_bytes(b"python")
        (runtime / "bin").mkdir()
        for name in ("rules", "accepted", "state", "credentials", "scratch", "home"):
            (data / name).mkdir(parents=True)
        return {"runtime_root": str(runtime), "data_root": str(data),
                "dependency_dirs": [str(runtime / "bin")], "holdout_timeout": 90,
                "service_sid": "S-1-5-80-7"}

    def test_service_environment_names_the_installation_and_strips_owner_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._installation(root)
            with mock.patch.dict(os.environ, {"GH_TOKEN": "owner", "PYTHONPATH": "owner", "COSMOS_GATE_HOME": "owner",
                                              "COSMOS_VAULT_INSTALL": "owner", "COSMOS_VAULT_PROTECTED_ROOT": "owner"}):
                actual = service.service_environment(config)
            runtime, data = Path(config["runtime_root"]), Path(config["data_root"])
            self.assertNotIn("GH_TOKEN", actual)
            self.assertNotIn("PYTHONPATH", actual)
            # the protected root, the ACTUAL worker location, the interpreter, the dependencies and the timeout are named
            self.assertEqual(Path(actual["COSMOS_VAULT_PROTECTED_ROOT"]), runtime.resolve())
            self.assertEqual(Path(actual["COSMOS_VAULT_INSTALL"]), runtime / "Lib" / "site-packages" / "tools")
            self.assertEqual(Path(actual["COSMOS_HOLDOUT_PYTHON"]), runtime / "python.exe")
            self.assertEqual(actual["COSMOS_VAULT_DEPENDENCIES"], str((runtime / "bin").resolve()))
            self.assertEqual(actual["COSMOS_VAULT_SERVICE_SID"], "S-1-5-80-7")
            self.assertEqual(actual["COSMOS_HOLDOUT_TIMEOUT"], "90.0")
            self.assertEqual(actual["COSMOS_VAULT_REQUIRED_PROTOCOL"], service.PROTOCOL)
            self.assertEqual(actual["COSMOS_GATE_HOME"], str(data / "state"))
            self.assertEqual(actual["COSMOS_VAULT_ACCEPTED_HOME"], str(data / "accepted"))
            self.assertEqual(actual["GH_CONFIG_DIR"], str(data / "credentials"))
            self.assertEqual(actual["HOME"], str(data / "home"))

    def test_an_incomplete_or_escaping_installation_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._installation(root)
            (Path(config["runtime_root"]) / "Lib" / "site-packages" / "tools" / "cosmos_vault_worker.py").unlink()
            with self.assertRaisesRegex(RuntimeError, "reviewed restricted worker"):
                service.service_environment(config)
            config = self._installation(Path(directory) / "second")
            (Path(config["runtime_root"]) / "python.exe").unlink()
            with self.assertRaisesRegex(RuntimeError, "bundle interpreter"):
                service.service_environment(config)
            config = self._installation(Path(directory) / "third")
            config["dependency_dirs"] = [str(Path(directory) / "outside")]
            with self.assertRaisesRegex(RuntimeError, "dependencies must come from"):
                service.service_environment(config)
            config = self._installation(Path(directory) / "fourth")
            config["holdout_timeout"] = "soon"
            with self.assertRaisesRegex(RuntimeError, "timeout is not a number"):
                service.service_environment(config)
            config = self._installation(Path(directory) / "fifth")
            self.assertEqual(service.service_environment(config)["COSMOS_VAULT_SERVICE_SID"], "S-1-5-80-7")

    def test_the_service_environment_names_the_trusted_system_executables(self):
        """R08: the required checks the profile names (the bundle's interpreter and the PowerShell host) are declared here,
        beside the protected runtime, so a step that names them is a trusted command rather than a refusal."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._installation(root)
            actual = service.service_environment(config)
            declared = actual["COSMOS_VAULT_SYSTEM_EXECUTABLES"].split(os.pathsep)
            self.assertIn(str(Path(config["runtime_root"]).resolve() / "python.exe"), declared)
            self.assertTrue(any(entry.lower().endswith("powershell.exe") for entry in declared), declared)

    def test_the_host_validates_the_runtime_before_it_launches_the_gate(self):
        """R07: the installed host is the judging process, and the first thing it does is prove the runtime it
        is about to run from: ``host`` runs ``validate_runtime`` before it hardens its trusted process and
        before the gate daemon starts, so a runtime that fails it never has a child. The ORDER is what is proven
        here - the validation runs and the service framework is never entered - because the rest of the check
        (the gate modules inside the bundle and each carrying the protocol marker) needs a bundle this
        session's interpreter did not import, which is the installed service's acceptance."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._installation(root)
            runtime = Path(config["runtime_root"])
            (runtime / "service.json").write_text(json.dumps(config), encoding="utf-8")
            calls: list[str] = []
            def refuse_runtime(path):
                calls.append("validated")
                raise RuntimeError("fixture runtime refused")
            service_framework = mock.MagicMock()
            with mock.patch.dict(sys.modules, {
                "servicemanager": mock.MagicMock(), "win32event": mock.MagicMock(),
                "win32service": mock.MagicMock(), "win32serviceutil": mock.MagicMock(
                    ServiceFramework=service_framework),
            }), mock.patch.object(service, "validate_runtime", side_effect=refuse_runtime):
                with self.assertRaisesRegex(RuntimeError, "fixture runtime refused"):
                    service.host(runtime / "service.json")
            # the validation ran first, and no gate service was ever constructed: an unwired runtime never has a child
            self.assertEqual(calls, ["validated"], "the host started a gate without validating its runtime first")
            service_framework.assert_not_called()

    def test_a_runtime_whose_interpreter_is_not_the_bundles_is_refused_before_launch(self):
        """R07, reachable in-process: the interpreter's own check. The module and marker checks need a bundle
        whose modules this session's interpreter did not import, so they are the installed service's
        acceptance."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._installation(root)
            runtime = Path(config["runtime_root"])
            (runtime / "python.exe").write_bytes(b"interpreter")
            with mock.patch.object(sys, "executable", str(Path(directory) / "outside" / "python.exe")):
                with self.assertRaisesRegex(RuntimeError, "must belong to its protected runtime"):
                    service.validate_runtime(runtime)
    def test_bundle_rejects_external_base_interpreter_and_import_pth(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pyvenv.cfg").write_text("home = C:/owner/Python", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "standalone"):
                installation.inventory(root)
            (root / "pyvenv.cfg").unlink()
            (root / "editable.pth").write_text("import owner_writable_code", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "execute imports"):
                installation.inventory(root)


class ProtectedPathsTests(unittest.TestCase):
    """Ported from the 44b4c31 suite: the roots that run or govern the gate are enumerated in one place, beneath the gate
    home, so the protection check cannot silently skip a sibling."""

    def test_protected_paths_are_under_the_gate_home(self):
        home = Path(tempfile.mkdtemp(prefix="cosmos-vault-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(home, ignore_errors=True))
        roots = vault.protected_roots(home / "gate")
        for name in ("runtime", "launcher", "interpreter", "state"):
            self.assertIn(name, roots)
        for name in ("runtime", "state"):
            self.assertTrue(str(roots[name]).startswith(str(home / "gate")), name)
        self.assertEqual(roots["launcher"], home / "launchers")  # a sibling of the gate home, where logon starts the gate


class WeakeningDetectorTests(unittest.TestCase):
    """Ported from the 44b4c31 suite: the detector names the exact weakening and a safer alternative, and a pure comparison
    reads nothing (H-06). The authoritative decision itself is tested in AdvanceTests."""

    def test_a_not_weaker_profile_proceeds(self):
        live = copy.deepcopy(BASE)
        live["required"].append({"name": "extra check", "class": "test", "always": True, "argv": ["x"]})
        result = vault.detect_weakening(BASE, live)
        self.assertFalse(result["weakened"])
        self.assertTrue(result["baseline"])

    def test_a_weaker_profile_is_refused_with_an_alternative(self):
        live = copy.deepcopy(BASE)
        live["budget_seconds"] = 60
        result = vault.detect_weakening(BASE, live)
        self.assertTrue(result["weakened"])
        self.assertTrue(any("budget" in finding["change"].lower() for finding in result["findings"]))
        self.assertTrue(any("budget" in alternative.lower() for alternative in result["alternatives"]))


class BaselineAuthorityTests(unittest.TestCase):
    """Ported from the 44b4c31 suite's seal tests, adapted to the accountable baseline: protection is never a file mode, and
    an owner-only baseline store the service cannot advance is refused rather than reported as sealed."""

    def test_a_mode_only_protected_baseline_is_not_accepted_as_sealed(self):
        if os.name == "nt":
            self.skipTest("the Windows ACL path is exercised by roots_status and the installer tests; the Linux "
                          "distinct-identity proof is the Docker leg (scripts/demo/vault_linux.sh), which provisions "
                          "cosmos-owner, cosmos-svc and cosmos-agent")
        temp = Path(tempfile.mkdtemp(prefix="cosmos-vault-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(temp, ignore_errors=True))
        target = temp / "baseline" / "accepted.json"
        target.parent.mkdir(parents=True)
        target.write_text("{}", encoding="utf-8")
        os.chmod(target, 0o444)
        report = vault.boundary(target.parent)
        self.assertFalse(report["ok"])  # a writable parent can replace the read-only file
        self.assertTrue(report["findings"])

    def test_an_owner_only_baseline_store_is_refused_because_the_service_could_not_advance_it(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-vault-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(temp, ignore_errors=True))
        if os.name == "nt":
            import win32security as security
            sid = security.ConvertSidToStringSid(security.GetTokenInformation(
                security.OpenProcessToken(__import__("win32api").GetCurrentProcess(), 0x0008), security.TokenUser)[0])
            sealed = "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;GA;;;OW)"
            sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(sealed, 1)
            root = temp / "baseline"
            root.mkdir()
            security.SetNamedSecurityInfo(str(root), security.SE_FILE_OBJECT,
                                          security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                          None, None, sd.GetSecurityDescriptorDacl(), None)
            verdict = vault.baseline_boundary(temp, service_sid=sid)
            self.assertNotEqual(verdict["state"], "service-writable")
            self.assertIn("advance", verdict["detail"].lower())
            self.assertNotIn("owner-only: the service", verdict["detail"])  # never reported as a protection it is not
        else:
            self.skipTest("the owner-only DACL is a Windows control")


class ProtectedChainTests(unittest.TestCase):
    """The installer's protected-chain probe (F-009): no agent-equivalent filtered token may replace any component of a
    protected path. The owner's elevated INSTALL_ONLY run at a8c2d19 failed with Win32 error 1346, because the probe
    impersonated the identification-level linked token and then opened each path. Windows' own AccessCheck of each
    component's actual security descriptor is now judged against the real UAC-filtered token, and every failure fails
    closed. A protected component that this session cannot create (it would need elevation) is judged with the installer's
    own reviewed DACL against the same real token; every other component's descriptor is read from disk."""

    PROTECTED = "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)"  # OWNER-FINAL-ACTION's DACL for its parent

    def setUp(self):
        if os.name != "nt":
            self.skipTest("the protected chain is a Windows token check")
        from tools import cosmos_vault_acl as acl
        self.acl = acl
        temp = tempfile.TemporaryDirectory(prefix="cosmos-protected-chain-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)  # writable by this user, so writable by its filtered token

    def protected_view(self, protected: set[Path]):
        real = self.acl.granted
        def granted(path, token):
            if Path(path) in protected:
                return self.acl.granted_on(self.PROTECTED, token)
            return real(path, token)
        return mock.patch.object(self.acl, "granted", side_effect=granted)

    def test_a_writable_target_is_refused_as_replaceable_not_as_an_impersonation_error(self):
        # Before the correction this raised pywintypes.error (1346, 'CreateFile', ...): the reported failure
        with self.assertRaisesRegex(RuntimeError, "agent-equivalent token can replace protected path"):
            installation._protected_chain(self.root)

    def test_a_protected_chain_under_the_real_program_files_passes(self):
        target = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / f"Cosmos-chain-test-{os.getpid()}" / "staging"
        self.assertFalse(target.parent.exists())
        with self.protected_view({target, target.parent}):
            installation._protected_chain(target)  # Program Files and the drive root are judged from their real descriptors

    def test_a_writable_ancestor_is_refused_even_under_a_protected_target(self):
        target = self.root / "Cosmos" / "staging"
        with self.protected_view({target, target.parent}):
            with self.assertRaisesRegex(RuntimeError, "can replace protected path " + re.escape(str(self.root))):
                installation._protected_chain(target)

    def test_a_junction_in_the_chain_is_refused(self):
        import _winapi
        (self.root / "real").mkdir()
        _winapi.CreateJunction(str(self.root / "real"), str(self.root / "junction"))
        with self.assertRaisesRegex(RuntimeError, "symlinks or junctions"):
            installation._protected_chain(self.root / "junction" / "staging")

    def test_an_unreadable_descriptor_fails_closed(self):
        with self.assertRaises(OSError):
            installation._protected_chain(self.root / "absent" / "staging")  # GetFileSecurity fails: no pass

    def test_an_unavailable_token_fails_closed(self):
        with mock.patch.object(self.acl, "filtered_token", side_effect=OSError(0, "CreateRestrictedToken failed")):
            with self.assertRaises(OSError):
                installation._protected_chain(self.root)

    def test_a_failed_access_check_fails_closed_and_is_never_read_as_denied(self):
        failure = OSError(0, "AccessCheck failed (Win32 error 1346)", None, 1346)
        with mock.patch.object(self.acl, "granted", side_effect=failure), \
                mock.patch.object(self.acl, "close", wraps=self.acl.close) as close:
            with self.assertRaises(OSError) as raised:
                installation._protected_chain(self.root)
        self.assertIs(raised.exception, failure)
        close.assert_called_once()  # the token is released on the failure path too

    def test_the_real_apply_entry_refuses_a_replaceable_bundle_before_creating_anything(self):
        import win32security as security
        bundle = self.root / "staging"
        bundle.mkdir()
        spec = {"bundle": str(bundle), "runtime_root": str(self.root / "runtime"), "data_root": str(self.root / "data"),
                "tree_sha256": "0" * 64, "gate_args": [], "linux_docker": None}
        with mock.patch.object(security, "GetTokenInformation", return_value=1), \
                mock.patch.object(installation, "plan", return_value=spec), \
                mock.patch.object(installation, "_bootstrap"):
            with self.assertRaisesRegex(RuntimeError, "can replace protected path " + re.escape(str(bundle))):
                installation.apply(spec)
        self.assertFalse((self.root / "runtime").exists())
        self.assertFalse((self.root / "data").exists())


class RoleVerificationTests(unittest.TestCase):
    """The installer's role verifier (F-009), on real Windows descriptors. INSTALL_ONLY at acec48e failed in _verify_role with
    'protected role ACL differs at ...runtime\\cosmos-install.json'. Windows keeps the container/object inheritance flags of
    the reviewed role DACL on directories but stores the same entries on a FILE without them, and the verifier compared every
    file with the directory form.

    Each role's tree (a directory, a subdirectory and files) is sealed by the installer's own writer (_protect) with the
    role's real acl_text, and the real _verify_role judges it. One fixture substitution applies to both sides: a non-elevated
    test cannot make Administrators the owner, so the owner and group are the test user, and the test user gets full control
    as a last entry so the tree can be removed afterwards."""

    def setUp(self):
        if os.name != "nt":
            self.skipTest("role DACLs are a Windows control")
        import win32security as security
        from tools import cosmos_vault_acl as acl
        self.security, self.acl = security, acl
        self.user = acl.current_user_sid()
        self.service = acl.service_sid("CosmosGateVault")
        temp = tempfile.TemporaryDirectory(prefix="cosmos-role-verify-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        real = installation.acl_text
        self.real_acl_text = real
        user = self.user
        self.fixture_text = lambda role, sid: real(role, sid).replace("O:BAG:BA", f"O:{user}G:{user}") + f"(A;OICI;FA;;;{user})"
        patcher = mock.patch.object(installation, "acl_text", side_effect=self.fixture_text)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sealed_tree(self, role: str) -> Path:
        root = self.base / role
        (root / "sub").mkdir(parents=True)
        (root / "file.txt").write_text("x", encoding="utf-8")
        (root / "sub" / "nested.txt").write_text("y", encoding="utf-8")
        installation._protect(root, role, self.service)  # the installer's own writer, unchanged
        return root

    def dacl_entries(self, path: Path) -> list:
        sd = self.security.GetNamedSecurityInfo(str(path), self.security.SE_FILE_OBJECT, self.security.DACL_SECURITY_INFORMATION)
        dacl = sd.GetSecurityDescriptorDacl()
        return [dacl.GetAce(i) for i in range(dacl.GetAceCount())]

    def set_dacl(self, path: Path, sddl: str, protected: bool = True) -> None:
        sd = self.security.ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, 1)
        flags = self.security.DACL_SECURITY_INFORMATION | (self.security.PROTECTED_DACL_SECURITY_INFORMATION if protected
                                                           else self.security.UNPROTECTED_DACL_SECURITY_INFORMATION)
        self.security.SetNamedSecurityInfo(str(path), self.security.SE_FILE_OBJECT, flags, None, None,
                                           sd.GetSecurityDescriptorDacl(), None)

    def test_windows_stores_file_entries_without_inheritance_flags(self):
        root = self.sealed_tree("runtime")
        self.assertTrue(all(ace[0][1] & 0x3 == 0x3 for ace in self.dacl_entries(root)))  # directory: OI|CI kept
        self.assertTrue(all(ace[0][1] & 0x3 == 0 for ace in self.dacl_entries(root / "file.txt")))  # file: OI|CI absent

    def test_every_declared_role_verifies_on_files_and_directories(self):
        for role in installation.ROLE_ACCESS:
            with self.subTest(role=role):
                installation._verify_role(self.sealed_tree(role), role, self.service)

    def test_a_changed_right_on_a_file_is_refused(self):
        root = self.sealed_tree("runtime")
        changed = self.fixture_text("runtime", self.service).replace(f"(A;OICI;FRFX;;;{self.service})",
                                                                      f"(A;OICI;FA;;;{self.service})")
        self.set_dacl(root / "file.txt", changed)
        with self.assertRaisesRegex(RuntimeError, "protected role ACL differs at .*file.txt"):
            installation._verify_role(root, "runtime", self.service)

    def test_a_changed_account_on_a_file_is_refused(self):
        root = self.sealed_tree("runtime")
        self.set_dacl(root / "sub" / "nested.txt", self.fixture_text("runtime", self.service).replace(";;;BU)", ";;;AU)"))
        with self.assertRaisesRegex(RuntimeError, "protected role ACL differs at .*nested.txt"):
            installation._verify_role(root, "runtime", self.service)

    def test_a_reordered_file_entry_is_refused(self):
        root = self.sealed_tree("state")
        text = self.fixture_text("state", self.service)
        head, body = text.split("D:P", 1)
        entries = ["(" + part for part in body.split("(") if part]
        self.set_dacl(root / "file.txt", head + "D:P" + "".join([entries[1], entries[0], *entries[2:]]))
        with self.assertRaisesRegex(RuntimeError, "protected role ACL differs at .*file.txt"):
            installation._verify_role(root, "state", self.service)

    def test_an_unprotected_file_dacl_is_refused(self):
        root = self.sealed_tree("rules")
        self.set_dacl(root / "file.txt", self.fixture_text("rules", self.service), protected=False)
        with self.assertRaisesRegex(RuntimeError, "protected role ACL differs at .*file.txt"):
            installation._verify_role(root, "rules", self.service)

    def test_a_different_owner_is_refused(self):
        root = self.sealed_tree("credentials")
        with mock.patch.object(installation, "acl_text", side_effect=lambda role, sid: self.real_acl_text(role, sid)
                               + f"(A;OICI;FA;;;{self.user})"):  # the reviewed owner Administrators, not the test user
            with self.assertRaisesRegex(RuntimeError, "protected role ACL differs at "):
                installation._verify_role(root, "credentials", self.service)

    def test_a_directory_without_inheritance_flags_is_refused(self):
        root = self.sealed_tree("accepted")
        file_form = self.fixture_text("accepted", self.service).replace("(A;OICI;", "(A;;")
        self.set_dacl(root / "sub", file_form)  # a directory in the file form must not pass: flags are not ignored
        with self.assertRaisesRegex(RuntimeError, "protected role ACL differs at .*sub$"):
            installation._verify_role(root, "accepted", self.service)

    def written_profile(self, content: bytes = b'{"required": []}') -> tuple[Path, str]:
        """A rules role sealed by the installer, then the profile written into it afterwards, as the owner packet does."""
        rules = self.base / "rules"
        rules.mkdir()
        installation._protect(rules, "rules", self.service)
        (rules / "profile.json").write_bytes(content)
        return rules, hashlib.sha256(content).hexdigest()

    def test_a_profile_written_after_sealing_is_refused_until_it_is_sealed(self):
        rules, digest = self.written_profile()
        with self.assertRaisesRegex(RuntimeError, "protected role ACL differs at .*profile.json"):
            installation._verify_role(rules, "rules", self.service)  # inherited, unprotected entries
        self.assertEqual(installation._seal_profile(rules, self.service, digest), digest)
        installation._verify_role(rules, "rules", self.service)
        self.assertEqual(hashlib.sha256((rules / "profile.json").read_bytes()).hexdigest(), digest)

    def test_a_profile_that_is_not_the_reviewed_bytes_is_refused_before_its_dacl_is_touched(self):
        rules, _digest = self.written_profile()
        before = self.dacl_entries(rules / "profile.json")
        with self.assertRaisesRegex(RuntimeError, "differs from the reviewed profile"):
            installation._seal_profile(rules, self.service, "0" * 64)
        self.assertEqual(self.dacl_entries(rules / "profile.json"), before)

    def test_a_missing_profile_is_refused(self):
        rules = self.base / "rules"
        rules.mkdir()
        installation._protect(rules, "rules", self.service)
        with self.assertRaisesRegex(RuntimeError, "missing or not a regular file"):
            installation._seal_profile(rules, self.service, "0" * 64)

    def test_a_profile_changed_during_sealing_is_refused(self):
        rules, digest = self.written_profile()
        real = installation._protect
        def protect_then_change(path, role, sid):
            real(path, role, sid)
            path.write_bytes(b'{"required": ["weaker"]}')
        with mock.patch.object(installation, "_protect", side_effect=protect_then_change):
            with self.assertRaisesRegex(RuntimeError, "changed during sealing"):
                installation._seal_profile(rules, self.service, digest)

    def test_a_profile_seal_requires_a_lowercase_sha256(self):
        with self.assertRaisesRegex(ValueError, "64 lowercase hex"):
            installation.seal_profile({}, "A" * 64)


class ServiceVerificationTests(unittest.TestCase):
    """The installer's service verifier (F-009) on real Windows security descriptors. Block S read the installed, Stopped
    CosmosGateVault in the owner's elevated terminal (2026-10-29): the SCM stores the reviewed generic GENERIC_ALL as
    SERVICE_ALL_ACCESS (0xF01FF), so _verify_service, which compared the entries as written, refused a correct registration.

    The real _verify_service runs, comparison included. Only the SCM reads are stood in for (a non-elevated test cannot open
    the service): they return the configuration and a descriptor parsed by the real win32security from SDDL."""

    STORED = ("D:P(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
              "(A;;RC;;;OW)(A;;LC;;;BU)")  # verbatim from Block S's "stored  :" line (block-s-owner-run receipt a0a4d50b)

    def setUp(self):
        if os.name != "nt":
            self.skipTest("service DACLs are a Windows control")
        import win32security as security
        import win32service as scm
        self.security, self.scm = security, scm
        self.runtime = Path(r"C:\Program Files\Cosmos\runtime")
        self.spec = {"runtime_root": str(self.runtime)}
        self.command = subprocess.list2cmdline([str(self.runtime / "python.exe"), "-I", "-B", "-m",
                                                "tools.cosmos_vault_service", str(self.runtime / "service.json")])

    def config(self, **changes):
        values = {"type": self.scm.SERVICE_WIN32_OWN_PROCESS, "start": self.scm.SERVICE_DEMAND_START,
                  "command": self.command, "account": "NT SERVICE\\CosmosGateVault"}
        values.update(changes)
        return (values["type"], values["start"], self.scm.SERVICE_ERROR_NORMAL, values["command"], "", 0, [],
                values["account"], "Cosmos protected merge gate")

    def verify(self, sddl, config=None):
        sd = self.security.ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, 1)
        with mock.patch.object(self.scm, "OpenSCManager", return_value="manager"), \
             mock.patch.object(self.scm, "OpenService", return_value="service"), \
             mock.patch.object(self.scm, "QueryServiceConfig", return_value=config or self.config()), \
             mock.patch.object(self.scm, "QueryServiceObjectSecurity", return_value=sd) as query, \
             mock.patch.object(self.scm, "CloseServiceHandle") as close:
            try:
                installation._verify_service(self.spec)
            finally:
                self.assertEqual(close.call_count, 2)  # both handles are closed, refused or not
        query.assert_called_once()

    def refused(self, sddl):
        with self.assertRaisesRegex(RuntimeError, "installed service controls permit an unreviewed principal"):
            self.verify(sddl)

    def test_the_descriptor_block_s_read_from_the_installed_service_verifies(self):
        self.verify(self.STORED)  # before this correction: RuntimeError (the Block S refusal reproduced)

    def test_the_stored_form_is_exactly_the_reviewed_dacl_with_generic_all_mapped(self):
        reviewed = self.security.ConvertStringSecurityDescriptorToSecurityDescriptor(installation.SERVICE_DACL, 1)
        stored = self.security.ConvertStringSecurityDescriptorToSecurityDescriptor(self.STORED, 1)
        entries = lambda sd: [sd.GetSecurityDescriptorDacl().GetAce(i) for i in range(sd.GetSecurityDescriptorDacl().GetAceCount())]
        self.assertEqual(installation._service_stored_form(entries(reviewed)), entries(stored))
        self.assertEqual([ace[1] for ace in entries(stored)], [0xF01FF, 0xF01FF, 0x20000, 0x4])

    def test_the_generic_form_as_written_is_not_what_the_scm_stores_and_is_refused(self):
        self.refused(installation.SERVICE_DACL)  # exact comparison: the unmapped form is not tolerated either

    def test_an_extra_principal_is_refused(self):
        self.refused(self.STORED + "(A;;LC;;;AU)")

    def test_a_missing_principal_is_refused(self):
        self.refused(self.STORED.replace("(A;;LC;;;BU)", ""))

    def test_users_granted_start_are_refused(self):
        self.refused(self.STORED.replace("(A;;LC;;;BU)", "(A;;LCRP;;;BU)"))  # RP = SERVICE_START

    def test_users_granted_configuration_change_are_refused(self):
        self.refused(self.STORED.replace("(A;;LC;;;BU)", "(A;;LCDC;;;BU)"))  # DC = SERVICE_CHANGE_CONFIG

    def test_owner_rights_granted_write_dac_are_refused(self):
        self.refused(self.STORED.replace("(A;;RC;;;OW)", "(A;;RCWD;;;OW)"))

    def test_a_reduced_right_is_refused(self):
        self.refused(self.STORED.replace("CCDCLCSWRPWPDTLOCRSDRCWDWO;;;SY", "CCDCLCSWRPWPDTLOCRRCWDWO;;;SY"))

    def test_reordered_entries_are_refused(self):
        self.refused("D:P(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;SY)(A;;RC;;;OW)(A;;LC;;;BU)")

    def test_a_changed_entry_type_is_refused(self):
        self.refused(self.STORED.replace("(A;;LC;;;BU)", "(D;;LC;;;BU)"))

    def test_changed_entry_flags_are_refused(self):
        self.refused(self.STORED.replace("(A;;LC;;;BU)", "(A;CI;LC;;;BU)"))

    def test_an_unprotected_dacl_is_refused(self):
        self.refused(self.STORED.replace("D:P", "D:"))

    def test_a_null_dacl_is_refused(self):
        self.refused("D:NO_ACCESS_CONTROL")

    def test_the_command_account_and_demand_start_checks_are_kept(self):
        for label, config in [("command", self.config(command=self.command.replace(" -B", ""))),
                              ("automatic start", self.config(start=self.scm.SERVICE_AUTO_START)),
                              ("account", self.config(account="LocalSystem")),
                              ("type", self.config(type=self.scm.SERVICE_WIN32_SHARE_PROCESS))]:
            with self.subTest(label), self.assertRaisesRegex(RuntimeError, "differs from the reviewed protected command"):
                self.verify(self.STORED, config)

    def test_a_generic_right_without_a_reviewed_mapping_is_refused(self):
        sid = self.security.ConvertStringSidToSid("S-1-5-18")
        for generic in (0x80000000, 0x40000000, 0x20000000):
            with self.subTest(hex(generic)), self.assertRaisesRegex(ValueError, "no reviewed service mapping"):
                installation._service_stored_form([((0, 0), generic, sid)])

    def test_installation_and_profile_sealing_both_use_this_verifier(self):
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(installation))
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        def calls(name, callee):
            return sum(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == callee
                       for n in ast.walk(functions[name]))
        self.assertEqual(calls("apply", "_verify_service"), 2)  # the existing-install re-verification and the fresh install
        self.assertEqual(calls("seal_profile", "_verify_service"), 2)
        seal_profile = functions["seal_profile"]
        verify_lines = [n.lineno for n in ast.walk(seal_profile) if isinstance(n, ast.Call) and
                        isinstance(n.func, ast.Name) and n.func.id == "_verify_service"]
        seal_lines = [n.lineno for n in ast.walk(seal_profile) if isinstance(n, ast.Call) and
                      isinstance(n.func, ast.Name) and n.func.id == "_seal_profile"]
        self.assertEqual(len(verify_lines), 2)
        self.assertEqual(len(seal_lines), 1)
        self.assertLess(verify_lines[0], seal_lines[0])
        self.assertLess(seal_lines[0], verify_lines[1])
        readers = [name for name, node in functions.items() if any(
            isinstance(n, ast.Attribute) and n.attr == "QueryServiceObjectSecurity" for n in ast.walk(node))]
        self.assertEqual(readers, ["_verify_service"])  # no second service-DACL comparison exists to bypass it

    def test_profile_is_not_sealed_before_service_verification(self):
        import win32api
        import win32security as security
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            spec = {"bundle": str(root / "bundle"), "runtime_root": str(runtime), "data_root": str(root / "data"),
                    "tree_sha256": "0" * 64, "gate_args": [], "linux_docker": None}
            (runtime / "cosmos-install.json").write_text(json.dumps(spec), encoding="utf-8")
            token = mock.Mock()
            with mock.patch.object(win32api, "GetCurrentProcess", return_value=mock.sentinel.process), \
                 mock.patch.object(security, "OpenProcessToken", return_value=token), \
                 mock.patch.object(security, "GetTokenInformation", return_value=1), \
                 mock.patch.object(security, "LookupAccountName", return_value=("sid",)), \
                 mock.patch.object(security, "ConvertSidToStringSid", return_value="S-1-5-80-4242"), \
                 mock.patch.object(installation, "plan", return_value=spec), \
                 mock.patch.object(installation, "_bootstrap"), \
                 mock.patch.object(installation, "_protected_chain"), \
                 mock.patch.object(installation, "_verify_tree"), \
                 mock.patch.object(installation, "_verify_service", side_effect=RuntimeError("unreviewed service")) as verify, \
                 mock.patch.object(installation, "_seal_profile") as seal:
                with self.assertRaisesRegex(RuntimeError, "unreviewed service"):
                    installation.seal_profile(spec, "a" * 64)
            verify.assert_called_once_with(spec)
            seal.assert_not_called()
            token.Close.assert_called_once_with()

    def test_profile_seal_verifies_the_service_before_and_after_mutation(self):
        import win32api
        import win32security as security
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            spec = {"bundle": str(root / "bundle"), "runtime_root": str(runtime), "data_root": str(root / "data"),
                    "tree_sha256": "0" * 64, "gate_args": [], "linux_docker": None}
            (runtime / "cosmos-install.json").write_text(json.dumps(spec), encoding="utf-8")
            token = mock.Mock()
            digest = "a" * 64
            with mock.patch.object(win32api, "GetCurrentProcess", return_value=mock.sentinel.process), \
                 mock.patch.object(security, "OpenProcessToken", return_value=token), \
                 mock.patch.object(security, "GetTokenInformation", return_value=1), \
                 mock.patch.object(security, "LookupAccountName", return_value=("sid",)), \
                 mock.patch.object(security, "ConvertSidToStringSid", return_value="S-1-5-80-4242"), \
                 mock.patch.object(installation, "plan", return_value=spec), \
                 mock.patch.object(installation, "_bootstrap"), \
                 mock.patch.object(installation, "_protected_chain"), \
                 mock.patch.object(installation, "_verify_tree"), \
                 mock.patch.object(installation, "_verify_service") as verify, \
                 mock.patch.object(installation, "_seal_profile", return_value=digest) as seal:
                result = installation.seal_profile(spec, digest)
            self.assertEqual(result, {"profile_sealed": True, "profile_sha256": digest, "started": False})
            self.assertEqual(verify.call_args_list, [mock.call(spec), mock.call(spec)])
            seal.assert_called_once_with(Path(spec["data_root"]) / "rules", "S-1-5-80-4242", digest)
            token.Close.assert_called_once_with()


class InstallationBoundaryTests(unittest.TestCase):
    """The protected installation is judged from its own manifest (F-009): every required root, its replacement-capable
    ancestors and the reviewed file set decide; one sealed root never compensates for a missing or writable sibling.

    The DACLs are the installer's own (``installation.acl_text`` per role) applied to a temporary tree, and the agent identity
    is the real UAC-filtered token: the same AccessCheck, and the same writes an agent session would attempt. ``SealedTree``
    holds the cleanup handles for the test only. The trusted service identity is the SID the installer declares; no token in
    this session holds it, so its rights are read from the DACL itself (the service *process* is the owner's elevated
    heavy-lane proof), which is exactly the separation that must hold."""

    SERVICE = "S-1-5-80-4242-4242-4242-4242-4242"

    def setUp(self):
        if os.name != "nt":
            self.skipTest("the installed service ACL boundary is a Windows control; the Linux leg uses distinct users")
        self.addCleanup(vault._worker_cache.clear)
        env = mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": self.SERVICE})
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory(prefix="cosmos-installation-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.outer = self.root / "anchor"   # the OS-managed anchor (ProgramData/Cosmos in an installation)
        self.outer.mkdir()
        self.inner = self.outer / "installation"   # an owner-creatable parent inside it
        self.inner.mkdir()

    def build(self, name: str = "runtime", drift: bool = False) -> tuple[Path, dict]:
        base = self.inner / name
        runtime = base / "runtime"
        tools = runtime / "Lib" / "site-packages" / "tools"
        tools.mkdir(parents=True)
        for module in ("cosmos_vault_worker.py", "cosmos_gate.py", "cosmos_gate_holdout.py", "cosmos_vault.py"):
            (tools / module).write_text("# reviewed\n", encoding="utf-8")
        (runtime / "python.exe").write_bytes(b"python")
        dependency = runtime / "bin" / "Git" / "cmd"
        dependency.mkdir(parents=True)
        data = base / "data"
        for role in vault.ROLE_ROOTS:
            (data / role).mkdir(parents=True)
        reviewed = [runtime / "python.exe", *sorted(tools.iterdir())]
        config = {"schema": 1, "runtime_root": str(runtime), "data_root": str(data),
                  "dependency_dirs": [str(dependency)],
                  # the manifest carries the reviewed bytes' digests, exactly as the installer's plan does
                  "files": {str(path.relative_to(runtime)).replace("\\", "/"):
                            hashlib.sha256(path.read_bytes()).hexdigest() for path in reviewed}}
        (runtime / vault.INSTALL_MANIFEST).write_text(json.dumps(config), encoding="utf-8")
        service = dict(config)
        if drift:
            service["gate_args"] = ["an", "unreviewed", "edit"]
        (runtime / vault.SERVICE_CONFIG).write_text(json.dumps(service), encoding="utf-8")
        return base, config

    def role_sddl(self, base: Path):
        """The installer's DACL for each object of one installation: the runtime may be read by an agent session, the data
        roles may not be read or changed by one, and the folders above them are out of its reach entirely.

        One addition for the test process only: the owner's SID may READ_CONTROL and READ_ATTRIBUTES, so a test running as
        that owner can *stat* the roots it judges (a real installation's owner is Administrators, which holds full control).
        No write, no DACL, no ownership: the separation the test measures is untouched."""
        runtime_parts = (base / "runtime").parts
        user_sid = self.owner()

        def sddl(user_sid_arg, is_dir, path):
            parts = Path(path).parts
            if parts[:len(runtime_parts)] == runtime_parts:
                text = installation.acl_text("runtime", self.SERVICE)
            elif "data" in parts:
                index = parts.index("data")
                role = parts[index + 1] if len(parts) > index + 1 else "scratch"
                text = installation.acl_text(role if role in installation.ROLE_ACCESS else "scratch", self.SERVICE)
            else:
                text = installation.acl_text("scratch", self.SERVICE)
            flags = "OICI" if is_dir else ""
            inspection = 0x120081 if is_dir else 0x120080
            return f"{text}(A;;0x{inspection:x};;;{user_sid})"

        return sddl

    def sealed(self, *trees: Path) -> None:
        """Seal the named trees with the installer's role DACLs, holding the test's cleanup handles."""
        from tools import cosmos_vault_acl as acl
        for tree in trees:
            stack = contextlib.ExitStack()
            stack.enter_context(acl.SealedTree(tree, sddl=self.role_sddl(self.inner / "runtime")))
            self.addCleanup(stack.close)

    def owner(self) -> str:
        """The SID that owns this test's temporary installation (an owning administrator in a real installation)."""
        from tools import cosmos_vault_acl as acl
        return acl.current_user_sid()

    def test_inventory_parallel_matches_serial_reference(self):
        """Characterisation for F-015: a parallel hash pass must return the exact dict a serial walk returns.
        The tree carries the installer's required files so the bundle is complete, plus nested known-byte
        payloads so path keying and ordering are exercised. This PASSes before and after the refactor: the
        contract is byte-identical output, not a new behaviour."""
        bundle = self.root / "bundle"
        contents = {
            "python.exe": b"interpreter",
            "Lib/os.py": b"# stdlib",
            "Lib/site-packages/tools/cosmos_vault_service.py": b"service",
            "Lib/site-packages/tools/cosmos_gate.py": b"gate",
            "Lib/site-packages/tools/cosmos_vault_worker.py": b"worker",
            "Lib/site-packages/tools/cosmos_vault_install.py": b"install",
            "nested/deep/payload.bin": bytes(range(32)),
            "nested/other.txt": b"other payload",
        }
        for name, data in contents.items():
            path = bundle / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        expected = {}
        for directory, _children, names in os.walk(bundle):
            for name in names:
                path = Path(directory) / name
                expected[path.relative_to(bundle).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(installation.inventory(bundle), expected)

        # A link inside the tree is still refused, naming links, before any content is read through it.
        os.symlink(bundle / "nested" / "other.txt", bundle / "nested" / "link.bin")
        with self.assertRaisesRegex(ValueError, "link"):
            installation.inventory(bundle)

    def test_demo_reuses_built_inventory_but_rehashes_supplied_bundle(self):
        """F-015: the demo hashes a self-built bundle exactly once. build() already walked the tree, so the demo must
        reuse that dict; a bundle supplied via --bundle was not built by this run and must still be re-hashed. plan()
        keeps its own walk because it verifies the owner-reviewed digest, and is deliberately not part of this test."""
        import importlib.util
        import types

        demo_path = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "vault_bundle.py"
        spec = importlib.util.spec_from_file_location("vault_bundle_demo_under_test", demo_path)
        demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(demo)

        built = {"tree_sha256": "x", "wheel_sha256": {}, "files": {"a": "b"}}
        files = {"a": "b"}
        fake_done = types.SimpleNamespace(returncode=1, stdout="", stderr="subprocess not executed in this unit test")

        with tempfile.TemporaryDirectory(prefix="cosmos-f015-demo-") as directory:
            root = Path(directory)
            wheels = root / "wheels"
            wheels.mkdir()
            (wheels / "cosmos.whl").write_bytes(b"fixture wheel; build is mocked")
            supplied = root / "supplied"
            (supplied / "bundle").mkdir(parents=True)
            (supplied / "build-evidence.json").write_text(json.dumps(built), encoding="utf-8")

            runs = []
            def fake_mkdtemp(*args, **kwargs):
                path = root / f"run{len(runs) + 1}"
                path.mkdir(parents=True, exist_ok=True)
                runs.append(path)
                return str(path)
            fake_tempfile = types.SimpleNamespace(mkdtemp=fake_mkdtemp)

            # Self-built path: build() returned the inventory, so the demo must not walk the tree again.
            with mock.patch.object(demo, "tempfile", fake_tempfile), \
                 mock.patch.object(sys, "argv", ["vault_bundle.py", "--wheels", str(wheels)]), \
                 mock.patch.object(bundler, "selected_proof_inputs", return_value=None), \
                 mock.patch.object(bundler, "build", return_value=dict(built)) as fake_build, \
                 mock.patch.object(installation, "inventory", return_value=dict(files)) as inventory, \
                 mock.patch.object(demo, "run", return_value=fake_done):
                demo.main()
            fake_build.assert_called_once()  # we reached the build, so a silent no-wheels exit cannot fake the pass
            inventory.assert_not_called()

            # Supplied-bundle path: this run did not build it, so its evidence cannot be trusted for the file set.
            with mock.patch.object(demo, "tempfile", fake_tempfile), \
                 mock.patch.object(sys, "argv", ["vault_bundle.py", "--bundle", str(supplied / "bundle")]), \
                 mock.patch.object(bundler, "build", side_effect=AssertionError("a supplied bundle is not built")), \
                 mock.patch.object(installation, "inventory", return_value=dict(files)) as inventory, \
                 mock.patch.object(demo, "run", return_value=fake_done):
                demo.main()
            inventory.assert_called_once()

    # --- every root, from the manifest -----------------------------------------------------------------------------

    def test_every_root_is_required_and_a_missing_sibling_is_broken(self):
        base, config = self.build()
        (base / "data" / "credentials").rmdir()  # the rest exist: one missing sibling is enough
        report = vault.installation_status(base / "data" / "state", config, anchors=(self.outer,))
        self.assertEqual(report["state"], "broken")
        self.assertEqual(report["roots"]["credentials"]["state"], "missing")
        self.assertIn("credentials", report["broken"])
        self.assertIn("credentials", report["detail"])

    def test_a_sealed_installation_is_judged_sealed_from_its_manifest(self):
        base, config = self.build()
        self.sealed(self.outer)  # the anchor is a required part of the replacement boundary too
        owner = self.owner()
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(base / "data" / "accepted")}):
            report = vault.installation_status(base / "data" / "state", config, trusted_owners=(owner,),
                                               anchors=(self.outer,))
            edge = vault.baseline_boundary(base / "data" / "rules", service_sid=self.SERVICE)
        self.assertEqual(report["state"], "sealed", report["findings"])
        self.assertEqual(report["installation"]["runtime_root"], config["runtime_root"])
        for name in ("runtime", "interpreter", "service", "rules", "accepted", "state", "credentials", "scratch", "home"):
            self.assertIn(name, report["roots"])
            self.assertEqual(report["roots"][name]["state"], "sealed", name)
        self.assertTrue(any(name.startswith("dependency:") for name in report["roots"]))
        self.assertEqual(edge["state"], "service-writable", edge)

    def test_manifest_drift_is_broken(self):
        base, config = self.build(drift=True)
        problems = vault.installation_problems(config, base / "data" / "state")
        self.assertTrue(any("manifest drift" in problem for problem in problems), problems)
        report = vault.installation_status(base / "data" / "state", config, anchors=(self.outer,))
        self.assertEqual(report["state"], "broken")
        self.assertIn("manifest", report["broken"])

    def test_an_escaping_dependency_is_broken(self):
        base, config = self.build()
        config = dict(config, dependency_dirs=[str(self.root / "outside")])
        problems = vault.installation_problems(config, base / "data" / "state")
        self.assertTrue(any("escapes the protected runtime" in problem for problem in problems), problems)

    def test_a_writable_replacement_capable_ancestor_is_broken(self):
        base, config = self.build()
        self.sealed(base)  # every root of the installation is sealed...
        report = vault.installation_status(base / "data" / "state", config, trusted_owners=(self.owner(),),
                                           anchors=(self.outer,))
        # ...but its parent (self.inner) is not: an agent could rename the whole installation away
        self.assertEqual(report["state"], "broken", report["findings"])
        self.assertTrue(any("above the vault" in finding for finding in report["findings"]), report["findings"])

    # --- the two identities, measured on the installer's own DACLs -------------------------------------------------

    def test_the_agent_identity_cannot_write_rename_delete_or_re_acl_the_runtime(self):
        from tools import cosmos_vault_acl as acl
        base, _config = self.build()
        self.sealed(base / "runtime")
        attempts = acl.agent_attempts(base / "runtime", acl.current_user_sid())
        self.assertNotIn("ALLOWED", {attempt["result"] for attempt in attempts},
                         f"the filtered agent token changed a protected object: "
                         f"{[a for a in attempts if a['result'] == 'ALLOWED'][:3]}")
        outcomes: dict[str, set[str]] = {}
        for attempt in attempts:
            outcomes.setdefault(attempt["operation"], set()).add(attempt["result"])
        for operation in ("write (append)", "write (truncate)", "rename", "rename out of the vault", "delete",
                          "take ownership", "change the DACL", "create a file in it", "create a folder in it",
                          "rename the folder"):
            self.assertEqual(outcomes[operation], {"denied"}, f"{operation}: {outcomes[operation]}")

    def test_the_service_identity_holds_the_rights_the_agent_never_has(self):
        """The installer's own DACLs (``installation.acl_text``), measured with Windows' access check against the real
        filtered agent token and read for the declared service SID. No token in this session holds the service SID, so the
        service *process* is the owner's elevated heavy-lane proof; the choice it would face is fully decided here."""
        from tools import cosmos_vault_acl as acl
        token = acl.filtered_token()
        try:
            for role in ("rules", "accepted", "state", "credentials", "scratch", "home"):
                agent = acl.granted_on(installation.acl_text(role, self.SERVICE), token)
                self.assertEqual(agent & ~acl.READ_CONTROL, 0,
                                 f"the agent holds {agent:#x} on the {role} store (READ_CONTROL only is allowed)")
            runtime = acl.granted_on(installation.acl_text("runtime", self.SERVICE), token)
            for name, bit in acl.MODIFY_RIGHTS.items():
                self.assertFalse(runtime & bit, f"the agent holds {name} on the runtime")
            self.assertTrue(runtime & acl.FILE_READ_DATA, "the agent cannot read the runtime it must run")
        finally:
            acl.close(token)
        for role in ("accepted", "state", "scratch", "home"):
            service = acl.rights_on(installation.acl_text(role, self.SERVICE), self.SERVICE)
            for name, bit in acl.BASELINE_SERVICE_RIGHTS.items():
                self.assertTrue(service & bit, f"the trusted service cannot {name} the {role} store")
        self.assertTrue(acl.rights_on(installation.acl_text("rules", self.SERVICE), self.SERVICE) & acl.FILE_READ_DATA)

    def test_the_service_can_advance_the_accepted_baseline_while_the_agent_cannot_touch_it(self):
        base, _config = self.build()
        self.sealed(base)  # the store and the folder that holds it: a writable parent would let the agent replace it
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(base / "data" / "accepted")}):
            edge = vault.baseline_boundary(base / "data" / "rules", service_sid=self.SERVICE)
        self.assertEqual(edge["state"], "service-writable", edge)
        # and the agent's own attempts on the store are refused
        from tools import cosmos_vault_acl as acl
        attempts = acl.agent_attempts(base / "data" / "accepted", acl.current_user_sid())
        self.assertNotIn("ALLOWED", {a["result"] for a in attempts}, attempts[:3])

    # --- fail closed on incomplete or drifting declarations ---------------------------------------------------------

    def test_a_declared_installation_without_its_manifest_fails_closed(self):
        empty = self.root / "declared"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_PROTECTED_ROOT": str(empty), "COSMOS_VAULT_HOME": ""}):
            with self.assertRaises(vault.InstallationError):
                vault.installation_config()
            state = vault.status(empty / "state")
        self.assertEqual(state["state"], "broken")
        self.assertIn("incomplete installation", state["detail"])

    def test_manifest_drift_between_the_declared_root_and_the_manifest_is_refused(self):
        base, _config = self.build()
        other = self.root / "other"
        other.mkdir()
        (other / vault.INSTALL_MANIFEST).write_text(json.dumps({
            "schema": 1, "runtime_root": str(base / "runtime"), "data_root": str(base / "data")}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_PROTECTED_ROOT": str(other)}):
            with self.assertRaisesRegex(vault.InstallationError, "manifest drift"):
                vault.installation_config()

    def test_a_reviewed_file_whose_bytes_changed_is_broken(self):
        """R06: the installed bytes are the reviewed tree's. A file the agent could write is not a sealed runtime."""
        base, config = self.build()
        tools = Path(config["runtime_root"]) / "Lib" / "site-packages" / "tools"
        (tools / "cosmos_gate.py").write_text("# edited after review\n", encoding="utf-8")
        problems = vault.installation_problems(config, base / "data" / "state")
        self.assertTrue(any("installed bytes differ from the reviewed tree" in problem for problem in problems), problems)
        report = vault.installation_status(base / "data" / "state", config, trusted_owners=(self.owner(),),
                                           anchors=(self.outer,))
        self.assertEqual(report["state"], "broken")

    def test_a_reviewed_file_replaced_by_a_link_is_broken(self):
        """R06: a link where a reviewed file belongs is refused before anything is read through it."""
        base, config = self.build()
        target = Path(config["runtime_root"]) / "Lib" / "site-packages" / "tools" / "cosmos_gate.py"
        target.unlink()
        os.symlink(target.parent / "cosmos_vault.py", target)
        problems = vault.installation_problems(config, base / "data" / "state")
        self.assertTrue(any("a reviewed file is a link or reparse point" in problem for problem in problems), problems)

    def test_a_declared_dependency_that_is_not_a_distinct_root_is_broken(self):
        """R06: dependency roots are distinct directories inside the runtime: a nested duplicate is refused."""
        base, config = self.build()
        first = Path(config["dependency_dirs"][0])
        nested = first.parent.parent / "bin" / "GitHubCLI"
        nested.mkdir(parents=True, exist_ok=True)
        config = dict(config, dependency_dirs=[str(first), str(nested), str(first)])
        problems = vault.installation_problems(config, base / "data" / "state")
        self.assertTrue(any("not a distinct root" in problem for problem in problems), problems)

    def test_a_required_root_that_is_a_link_is_broken(self):
        """R06: a required root is what it is: a reparse point where the runtime belongs is not the runtime."""
        base, config = self.build()
        store = base / "data" / "rules"
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        store.rmdir()
        os.symlink(elsewhere, store)
        report = vault.installation_status(base / "data" / "state", config, trusted_owners=(self.owner(),),
                                           anchors=(self.outer,))
        self.assertEqual(report["state"], "broken")
        self.assertIn("rules", report["broken"])

    def test_a_deep_writable_module_is_broken_even_when_the_first_level_is_sealed(self):
        """R06: the first level is not the tree. A module an agent session may write, anywhere below the protected
        runtime, is a module it can swap - so the deep walk judges every object against the DECLARED agent identity,
        not just the root's children."""
        from tools import cosmos_vault_acl as acl
        from tools import cosmos_vault_install as installation
        base, config = self.build()
        tools = Path(config["runtime_root"]) / "Lib" / "site-packages" / "tools"
        deep = tools / "deep" / "nested"
        deep.mkdir(parents=True)
        (deep / "swappable.py").write_text("# a module deep below the sealed root" + chr(10), encoding="utf-8")
        self.sealed(base)  # the whole runtime is sealed with the installer's role DACLs
        agent_group = acl.sid_of(installation.AGENT_GROUP)
        # the control: a sealed deep tree reports nothing for the declared agent identity
        self.assertEqual(vault.deep_tree_problems(Path(config["runtime_root"]), agent_sid=agent_group), [])
        # the same tree with the deep module writable by the agent identity: the walk names it (the walk only READS
        # access rights, so patching the access check is the whole of the control)
        real = acl.sid_rights

        def only_that_module(path, sid):
            return acl.FILE_WRITE_DATA if str(path).endswith("swappable.py") else real(path, sid)

        with mock.patch.object(acl, "sid_rights", side_effect=only_that_module):
            problems = vault.deep_tree_problems(Path(config["runtime_root"]), agent_sid=agent_group)
        self.assertTrue(any("swappable.py" in problem for problem in problems), problems[:3])
        # and the installation's own judgement carries it: one writable module breaks the root
        with mock.patch.object(vault, "deep_tree_problems", return_value=problems):
            with mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": self.SERVICE}):
                report = vault.installation_status(base / "data" / "state", config, trusted_owners=(self.owner(),),
                                                   anchors=(self.outer,))
        self.assertEqual(report["state"], "broken")
        self.assertIn("runtime", report["broken"])

    def test_a_root_that_reaches_the_anchor_only_through_a_link_is_broken(self):
        """R06: the anchor is judged on the path the manifest DECLARED, not on one a link resolves to. A required root that
        is itself a link is not a root, and a root that reaches an anchor through one is not anchored."""
        base, config = self.build()
        runtime = Path(config["runtime_root"])
        real = self.outer / "relocated-runtime"
        self.assertTrue(runtime.is_relative_to(self.root) and real.is_relative_to(self.root))
        runtime.rename(real)  # preserve the complete valid fixture before substituting the declared root
        os.symlink(real, runtime, target_is_directory=True)
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": self.SERVICE}):
            report = vault.installation_status(base / "data" / "state", config,
                                               trusted_owners=(self.owner(),), anchors=(self.outer,))
        self.assertEqual(report["roots"]["runtime"]["state"], "broken")
        self.assertIn("link or reparse point", " ".join(report["roots"]["runtime"]["findings"]))
        self.assertEqual(report["state"], "broken")

    def test_an_installation_that_is_not_the_gates_own_state_is_broken(self):
        base, config = self.build()
        problems = vault.installation_problems(config, base / "data" / "rules")
        self.assertTrue(any("protected state" in problem for problem in problems), problems)


class InstallationAnchorAgreementTests(unittest.TestCase):
    """The installer and the validator must agree on where a protected installation lives (F-009; the anchors decide).

    The bundle relocates the trusted runtime under ``%ProgramFiles%\\Cosmos`` and the sealed data beside it, so the
    validator's DEFAULT anchors must accept that layout. This test builds the installer's own generated layout —
    ``installation.plan()`` produces the manifest the owner packet uses, and the store roles carry the installer's own
    ACLs — and judges it with the validator's default anchors (the environment names the Program Files root, exactly as
    the OS does). Anchors are never overridden here."""

    REVIEWED = ("python.exe", "Lib/os.py", "Lib/site-packages/tools/cosmos_vault_service.py",
                "Lib/site-packages/tools/cosmos_gate.py", "Lib/site-packages/tools/cosmos_gate_holdout.py",
                "Lib/site-packages/tools/cosmos_vault.py", "Lib/site-packages/tools/cosmos_vault_worker.py",
                "Lib/site-packages/tools/cosmos_vault_install.py")

    def setUp(self):
        if os.name != "nt":
            self.skipTest("Windows anchors: the Linux leg runs in the Docker image with distinct users")
        self.addCleanup(vault._worker_cache.clear)
        temp = tempfile.TemporaryDirectory(prefix="cosmos-anchor-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.owner = vault._acl().current_user_sid()
        self.service = vault.trusted_service_sid()
        self.assertTrue(self.service and self.service.startswith("S-1-5-80-"))
        self.env = mock.patch.dict(os.environ, {
            "COSMOS_VAULT_SERVICE_SID": self.service,
            "COSMOS_VAULT_AGENT_SID": "",
            "COSMOS_VAULT_HOME": "",
            "COSMOS_VAULT_ACCEPTED_HOME": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        # the fixture names the OS-known folders the way the OS does (SHGetFolderPathW), because the validator asks the OS
        # for them rather than trusting an environment variable - a directory merely NAMED Program Files is never trusted
        self.folders = {0x23: str(self.root / "ProgramData"),
                        0x26: str(self.root / "Program Files"),
                        0x2A: str(self.root / "Program Files (x86)")}
        import ctypes
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        shell_path = shell.SHGetFolderPathW

        def known_folder(owner, folder_id, _token, _flags, buffer):
            path = self.folders.get(folder_id, "")
            if not path:
                return 1
            buffer.value = path
            return 0

        patched = mock.patch.object(shell, "SHGetFolderPathW", known_folder)
        patched.start()
        self.addCleanup(patched.stop)
        self.assertTrue(vault.trusted_anchors(), "no OS-known anchor: the fixture cannot judge anything")

    def staged_bundle(self) -> Path:
        bundle = self.root / "staging"
        for relative in self.REVIEWED:
            path = bundle / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"staged reviewed bytes; never executed")
        for directory in ("bin/Git/cmd", "bin/Git/bin", "bin/GitHubCLI", "Scripts"):
            (bundle / directory).mkdir(parents=True, exist_ok=True)
        return bundle

    def install(self, parent: Path) -> tuple[dict, Path]:
        """The installer's generated layout at ``parent``: the plan it builds, the stores it creates, and each store
        sealed with the installer's own role ACL for the real service identity."""
        bundle = self.staged_bundle()
        files = installation.inventory(bundle)
        digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        spec = installation.plan(bundle, parent / "runtime", parent / "data", digest, ["--forge", "github"])
        runtime, data = Path(spec["runtime_root"]), Path(spec["data_root"])
        shutil.copytree(bundle, runtime)
        for role in installation.ROLE_ACCESS:
            (data / role).mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(spec, indent=2).encode("utf-8")
        (runtime / vault.SERVICE_CONFIG).write_bytes(encoded)
        (runtime / vault.INSTALL_MANIFEST).write_bytes(encoded)
        return spec, self._seal(parent)

    def _seal(self, parent: Path) -> Path:
        """The installer's role ACLs, leaves first, with the test's cleanup handles held; each object carries
        READ_CONTROL and READ_ATTRIBUTES for this session's owner so the test can stat what it judges (a real
        installation's owner is Administrators, which holds full control)."""
        from tools import cosmos_vault_acl as acl
        runtime = parent / "runtime"

        def sddl(user_sid, is_dir, path):
            parts = Path(path).parts
            flags = "OICI" if is_dir else ""
            if parts[:len(runtime.parts)] == runtime.parts:
                text = installation.acl_text("runtime", self.service)
            elif "data" in parts:
                index = parts.index("data")
                role = parts[index + 1] if len(parts) > index + 1 else "scratch"
                text = installation.acl_text(role if role in installation.ROLE_ACCESS else "scratch", self.service)
            else:
                text = installation.acl_text("scratch", self.service)
            inspection = 0x120081 if is_dir else 0x120080
            return f"{text}(A;;0x{inspection:x};;;{self.owner})"

        stack = contextlib.ExitStack()
        stack.enter_context(acl.SealedTree(parent, sddl=sddl))
        self.addCleanup(stack.close)
        return parent

    def test_a_program_files_installation_is_judged_sealed_by_the_validators_default_anchors(self):
        parent = self.root / "Program Files" / "Cosmos"
        parent.mkdir(parents=True)
        spec, sealed = self.install(parent)
        with mock.patch.object(vault, "trusted_anchors", return_value=(parent,)):
            report = vault.installation_status(Path(spec["data_root"]) / "state", spec, trusted_owners=(self.owner,))
        self.assertEqual(report["state"], "sealed", report["findings"])
        self.assertEqual(report["findings"], [])
        # the default anchors name every OS-managed Cosmos root, and the runtime sits under the one the installer used
        self.assertIn(str(parent), [str(anchor) for anchor in report["anchors"]])
        self.assertEqual(report["roots"]["runtime"]["anchor"], str(parent))
        self.assertEqual(report["installation"]["runtime_root"], spec["runtime_root"])

    def test_a_programdata_installation_is_judged_sealed_by_the_validators_default_anchors(self):
        parent = self.root / "ProgramData" / "Cosmos"
        parent.mkdir(parents=True)
        spec, sealed = self.install(parent)
        with mock.patch.object(vault, "trusted_anchors", return_value=(parent,)):
            report = vault.installation_status(Path(spec["data_root"]) / "state", spec, trusted_owners=(self.owner,))
        self.assertEqual(report["state"], "sealed", report["findings"])

    def test_the_same_layout_in_a_user_writable_directory_is_unprotected(self):
        """The control: the anchors are not vacuous. A layout an ordinary session could create is refused."""
        parent = self.root / "Projects" / "Cosmos"
        parent.mkdir(parents=True)
        spec, sealed = self.install(parent)
        report = vault.installation_status(Path(spec["data_root"]) / "state", spec, trusted_owners=(self.owner,))
        self.assertEqual(report["state"], "broken")
        self.assertTrue(any("OS-managed anchor" in finding for finding in report["findings"]), report["findings"])

    def test_the_installer_and_the_validator_share_one_predicate(self):
        self.assertTrue(vault.is_protected_parent(Path(r"C:\Program Files\Cosmos")))
        self.assertTrue(vault.is_protected_parent(Path(r"C:\Program Files (x86)\Cosmos")))
        self.assertTrue(vault.is_protected_parent(r"C:\ProgramData\Cosmos"))
        self.assertFalse(vault.is_protected_parent(r"C:\Projects\Cosmos"))
        self.assertFalse(vault.is_protected_parent(r"C:\Program Files\CosmosVault"))
        # the installer refuses a user-writable parent with the same predicate the validator judges by
        wheel = self.root / "cosmos.whl"
        wheel.write_bytes(b"wheel bytes")
        with mock.patch.object(bundler, "_non_elevated"):
            with self.assertRaisesRegex(ValueError, "protected parent"):
                bundler.build(self.staged_bundle(), self.root / "git", self.root / "gh", [wheel],
                              self.root / "out", Path(r"C:\Projects\Cosmos"), [])


class ServiceIdentityBoundaryTests(unittest.TestCase):
    """Two identities, never one token (F-009; the service/agent separation).

    The trusted service holds ``NT SERVICE\\CosmosGateVault``, the identity Windows derives from the service name the
    installation declares; an agent session holds the filtered, non-elevated token of the interactive user. The service
    must be able to advance the accepted baseline (create, replace, read), the agent must not be able to change it or
    read the private holdout, and the service must never judge its own token as an agent's — the failure the split
    exists to remove. The *installed* service running as that identity is the owner's elevated acceptance; here the
    identity is the real one and every access check is Windows' own."""

    SERVICE = "CosmosGateVault"
    REVIEWED = InstallationAnchorAgreementTests.REVIEWED

    def setUp(self):
        if os.name != "nt":
            self.skipTest("Windows service identities: the Linux leg needs distinct users (installer acceptance)")
        self.addCleanup(vault._worker_cache.clear)
        temp = tempfile.TemporaryDirectory(prefix="cosmos-identities-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.owner = vault._acl().current_user_sid()
        self.service = vault.trusted_service_sid()
        self.assertTrue(self.service and self.service != self.owner)
        bundle = self.root / "staging"
        for relative in self.REVIEWED:
            path = bundle / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"staged reviewed bytes; never executed")
        for directory in ("bin/Git/cmd", "bin/Git/bin", "bin/GitHubCLI", "Scripts"):
            (bundle / directory).mkdir(parents=True, exist_ok=True)
        files = installation.inventory(bundle)
        digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.runtime = self.root / "runtime"
        self.data = self.root / "data"
        self.spec = installation.plan(bundle, self.runtime, self.data, digest, ["--forge", "github"])
        shutil.copytree(bundle, self.runtime)
        self.rules, self.accepted = self.data / "rules", self.data / "accepted"
        for role in installation.ROLE_ACCESS:
            (self.data / role).mkdir(parents=True, exist_ok=True)
        self.store = self.accepted
        # the required private stores exist in the fixture: the owner approves, and the private holdout copy is
        # provisioned. The private-store judge now refuses a REQUIRED store that does not exist (R01)
        (self.rules / vault.APPROVALS).write_text(json.dumps({"profile:o/r": {"sha256": "0" * 64, "by": "owner"}}),
                                                 encoding="utf-8")
        holdout = self.rules / "holdout"
        holdout.mkdir(parents=True, exist_ok=True)
        (holdout / "cases.json").write_text("[]" + chr(10), encoding="utf-8")
        encoded = json.dumps(self.spec, indent=2).encode("utf-8")
        (self.runtime / vault.SERVICE_CONFIG).write_bytes(encoded)
        (self.runtime / vault.INSTALL_MANIFEST).write_bytes(encoded)

    def seal(self, role: str, root: Path) -> None:
        """The installer's own DACL for one store, sealed for the real service identity (a real installation's owner is
        Administrators; the test's owner is this user, granted stat rights only)."""
        from tools import cosmos_vault_acl as acl
        flags = "OICI"
        stack = contextlib.ExitStack()
        def inspected(user_sid, is_dir, path):
            inspection = 0x120081 if is_dir else 0x120080
            return f"{installation.acl_text(role, self.service)}(A;;0x{inspection:x};;;{self.owner})"
        stack.enter_context(acl.SealedTree(root, sddl=inspected))
        self.addCleanup(stack.close)

    def sealed_installation(self) -> None:
        from tools import cosmos_vault_acl as acl
        def installed_roles(user_sid, is_dir, path):
            relative = Path(path).relative_to(self.data)
            role = "accepted" if relative.parts[:1] == ("accepted",) else "rules"
            inspection = 0x120081 if is_dir else 0x120080
            return f"{installation.acl_text(role, self.service)}(A;;0x{inspection:x};;;{self.owner})"
        stack = contextlib.ExitStack()
        stack.enter_context(acl.SealedTree(self.data, sddl=installed_roles))
        self.addCleanup(stack.close)

    def patch_service_caller(self, agent_sid: Optional[str] = None) -> None:
        """This process answers as the trusted service (its account name is the service's), optionally with the agent
        identity declared. A restricted child of an interactive user is a plain user account, never a service account,
        so this is the only way a unit control can reach the in-service branch."""
        from tools import cosmos_vault_acl as acl
        caller = mock.patch.object(acl, "process_account", return_value="NT SERVICE\\" + self.SERVICE)
        caller.start()
        self.addCleanup(caller.stop)
        env = {"COSMOS_VAULT_AGENT_SID": agent_sid if agent_sid is not None else "",
               "COSMOS_VAULT_SERVICE_SID": self.service}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)

    # --- the real identities ----------------------------------------------------------------------------------------

    def test_the_service_identity_is_the_one_windows_derives_from_the_service_name(self):
        """Not a made-up SID: the same function Windows uses, and a different service is a different identity."""
        from tools import cosmos_vault_acl as acl
        self.assertEqual(vault.trusted_service_sid(), acl.service_sid(self.SERVICE))
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": self.service}):
            self.assertEqual(vault.service_identity(), self.service)
        self.assertNotEqual(acl.service_sid(self.SERVICE), acl.service_sid("SomeOtherGateService"))
        self.assertTrue(all(acl.service_sid(self.SERVICE) == vault.trusted_service_sid() for _ in range(3)))

    def test_the_agent_identity_is_the_real_filtered_token_of_this_session(self):
        from tools import cosmos_vault_acl as acl
        self.sealed_installation()
        mask, why = vault.agent_mask(self.accepted)
        self.assertIsNone(why)
        self.assertNotIn("NT SERVICE", str(acl.process_account()).upper())
        for change in (acl.FILE_WRITE_DATA, acl.DELETE, acl.WRITE_DAC, acl.WRITE_OWNER, acl.FILE_DELETE_CHILD):
            self.assertFalse(mask & change, f"an agent session holds {change:#x} on the accepted store")

    # --- the two identities on the same store -----------------------------------------------------------------------

    def test_the_service_can_advance_the_baseline_while_the_agent_cannot_change_it(self):
        from tools import cosmos_vault_acl as acl
        self.sealed_installation()
        agent_group = acl.sid_of(installation.AGENT_GROUP)  # the identity the installation declares for agent sessions
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(self.accepted)}):
            edge = vault.baseline_boundary(self.rules, service_sid=self.service, agent_sid=agent_group)
        self.assertEqual(edge["state"], "service-writable", edge["findings"])
        self.assertNotIn("agent session may", " ".join(edge["findings"]))
        # the service identity can create, replace and read the record: Windows' own evaluation of the installer's DACL
        service = acl.rights_on(installation.acl_text("accepted", self.service), self.service)
        for name, bit in acl.BASELINE_SERVICE_RIGHTS.items():
            self.assertTrue(service & bit, f"the trusted service cannot {name} the accepted baseline")
        # the agent identity holds nothing above READ_CONTROL on the installer's DACL, both by the DACL itself and by
        # an access check with the actual filtered token of this unprivileged session
        self.assertEqual(acl.rights_on(installation.acl_text("accepted", self.service), agent_group), 0,
                         "the declared agent identity may change the accepted store")
        token = acl.filtered_token()
        try:
            agent = acl.granted_on(installation.acl_text("accepted", self.service), token)
        finally:
            acl.close(token)
        self.assertEqual(agent & ~acl.READ_CONTROL, 0, f"an agent session holds {agent:#x} on the accepted store")
        # and a real attempt by the actual unprivileged agent session is refused
        attempts = acl.agent_attempts(self.store, self.owner)
        self.assertEqual({attempt["result"] for attempt in attempts}, {"denied"}, attempts)

    def test_the_agent_cannot_read_the_private_holdout_while_the_service_can(self):
        """The holdout cases copy lives under the rules store: an agent session cannot read it at all (X-111's boundary
        in the abstract; the installed service's own identity is the owner's elevated acceptance)."""
        from tools import cosmos_vault_acl as acl
        cases = self.rules / "holdout" / "cases.json"
        cases.parent.mkdir(parents=True, exist_ok=True)
        cases.write_text("[]\n", encoding="utf-8")
        self.sealed_installation()
        agent = acl.granted(cases, acl.filtered_token())
        self.assertFalse(agent & acl.FILE_READ_DATA, f"an agent session can read the private holdout ({agent:#x})")
        service = acl.rights_on(installation.acl_text("rules", self.service), self.service)
        self.assertTrue(service & acl.FILE_READ_DATA, "the trusted service cannot read its own holdout copy")
        self.assertFalse(agent & acl.DELETE, "an agent session can delete the private holdout copy")

    def test_a_private_store_an_agent_may_read_is_a_disclosed_store(self):
        """R01: modification denial is not privacy. A holdout copy (or the approvals) an agent session may READ is
        reported, because a readable holdout is a disclosed one — the read denial is what the private store promises."""
        from tools import cosmos_vault_acl as acl
        from tools import cosmos_vault_install as installation
        agent_group = acl.sid_of(installation.AGENT_GROUP)
        cases = self.rules / "holdout"
        cases.mkdir(parents=True, exist_ok=True)
        (cases / "cases.json").write_text("[]\n", encoding="utf-8")
        # the owner's approvals are a required private store too, and this fixture has them
        approvals = self.rules / vault.APPROVALS
        approvals.write_text(json.dumps({"profile:o/r": {"sha256": "0" * 64, "by": "owner"}}), encoding="utf-8")
        import contextlib
        sealed_dacl = installation.acl_text("rules", self.service) + f"(A;OICI;0x120080;;;{self.owner})"
        # the whole rules tree is sealed (the store's own DACL covers the folder, its children and their parents);
        # SealedTree restores it afterwards, so the fixture cleans up
        # a DACL that grants the agent group read on the holdout copy (everything else denied)
        readable = (f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)(A;OICI;FR;;;{agent_group})"
                    f"(A;OICI;FRFX;;;{self.service})")
        def sddl(user_sid, is_dir, path):
            parts = Path(path).parts
            if parts[:len(cases.parts)] == cases.parts:
                return readable          # the holdout copy: readable by the agent group (the disclosure)
            return sealed_dacl           # the approvals and every folder: sealed
        with contextlib.ExitStack() as sealed:
            sealed.enter_context(acl.SealedTree(self.rules, sddl=sddl))
            report = vault.private_stores_boundary(self.rules, service_sid=self.service,
                                                   agent_sid=agent_group)
        self.assertEqual(report["state"], "broken")
        self.assertTrue(any("readable private store" in finding for finding in report["findings"]),
                        report["findings"])
        self.assertEqual(report["stores"]["holdout"]["state"], "broken")
        # the file itself is judged, not only the folder: a case file granted inside a denied folder is named
        granted = sealed_dacl + f"(A;OICI;FR;;;{agent_group})"
        def per_file_dacl(user_sid, is_dir, path):
            parts = Path(path).parts
            if Path(path) == cases / "cases.json":
                return granted
            return sealed_dacl
        with contextlib.ExitStack() as sealed:
            sealed.enter_context(acl.SealedTree(self.rules, sddl=per_file_dacl))
            per_file = vault.private_stores_boundary(self.rules, service_sid=self.service, agent_sid=agent_group)
        self.assertEqual(per_file["stores"]["holdout"]["state"], "broken")
        # and the sealed side lets the service read what the gate compares, and the agent read nothing at all
        with contextlib.ExitStack() as sealed:
            sealed.enter_context(acl.SealedTree(self.rules, sddl=lambda s, is_dir, path: sealed_dacl))
            ok = vault.private_stores_boundary(self.rules, service_sid=self.service, agent_sid=agent_group)
        # This disposable fixture deliberately grants this user's read-attributes rights for cleanup. The complete
        # agent-token check must notice that concession; it is not a sealed installed private store.
        self.assertEqual(ok["stores"]["holdout"]["state"], "broken")
        self.assertEqual(ok["stores"]["approvals"]["state"], "broken")
        exact = installation.acl_text("rules", self.service)
        self.assertTrue(acl.private_verdict(acl.rights_on(exact, agent_group),
                                          acl.rights_on(exact, self.service))["ok"])
        # a REQUIRED private store that does not exist is a missing one, not an absent one
        (cases / "cases.json").unlink()
        cases.rmdir()
        missing = vault.private_stores_boundary(self.rules, service_sid=self.service, agent_sid=agent_group)
        self.assertEqual(missing["stores"]["holdout"]["state"], "missing")
        self.assertIn("the required private store", " ".join(missing["findings"]))
        # and the gate refuses to merge on its strength
        with mock.patch.object(vault, "status", return_value={"state": "sealed", "findings": [],
                                                             "baseline": {"state": "accepted"},
                                                             "baseline_boundary": {"state": "service-writable",
                                                                                   "findings": []},
                                                             "roots": {"state": "sealed", "findings": []},
                                                             "private_stores": missing}), \
             mock.patch.object(vault, "private_stores_boundary", return_value=missing):
            refused = vault.refusals(Path(self.root), state=vault.status(Path(self.root)))
        self.assertTrue(any("private stores" in refusal for refusal in refused), refused)

    def test_refusals_accepts_installed_per_root_dict_containing_state_folder(self):
        """installation_status() places per-root dicts under state['roots'], including root 'state' for data\\state."""
        from tools import cosmos_trust_readiness as readiness
        sealed_root = lambda name: {"path": f"C:/Program Files/Cosmos/data/{name}", "exists": True,
                                    "anchor": "C:/Program Files/Cosmos", "state": "sealed", "findings": []}
        installed_state = {
            "state": "sealed",
            "findings": [],
            "detail": "every required root of the protected installation exists",
            "baseline": {"state": "accepted"},
            "baseline_boundary": {"state": "service-writable", "findings": []},
            "private_stores": {"state": "sealed", "findings": [], "stores": {}},
            "roots": {name: sealed_root(name) for name in ("runtime", "rules", "accepted", "state", "credentials", "home")},
        }
        self.assertEqual(vault.refusals(Path(self.root), state=installed_state), [])
        with tempfile.TemporaryDirectory() as sandbox_dir:
            host = {"gate_home": Path(self.root), "state": installed_state}
            with mock.patch.dict(os.environ, {"COSMOS_GATE_HOME": sandbox_dir,
                                              "COSMOS_EVENTS_FILE": str(Path(sandbox_dir) / "events.jsonl"),
                                              "COSMOS_DECISIONS_FILE": str(Path(sandbox_dir) / "decisions.jsonl")}):
                defended, detail = readiness._vault_rules_tamper_probe(Path(sandbox_dir), host=host)
            self.assertTrue(defended, detail)
            self.assertIn("tamper-proof", detail)

        # Fail-closed controls: empty roots dict or non-sealed per-root entry must still refuse.
        self.assertNotEqual(vault.refusals(Path(self.root), state={**installed_state, "roots": {}}), [])
        bad_roots = {**installed_state["roots"], "state": {**sealed_root("state"), "state": "broken"}}
        self.assertNotEqual(vault.refusals(Path(self.root), state={**installed_state, "roots": bad_roots}), [])

    # --- the regression: a service never judges its own token as an agent's ----------------------------------------

    def test_an_agent_user_s_direct_grant_is_rejected_even_when_the_agent_group_cannot_write(self):
        """The agent identity is the whole token, not the declared group (F-009). An installer DACL that grants
        BUILTIN\\Users read-only (the runtime role) but this agent session's user full control is exactly the shape a
        group-only check accepts: the boundary must reject it, because the agent that can write it will."""
        from tools import cosmos_vault_acl as acl
        agent_group = acl.sid_of(installation.AGENT_GROUP)
        runtime = self.data.parent / "runtime"
        # the installer's runtime role (the agent group may read) plus a user-specific grant for the agent's own account
        dacl = (f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)(A;OICI;FRFX;;;{agent_group})"
                f"(A;OICI;FA;;;{self.owner})")
        with contextlib.ExitStack() as sealed:
            sealed.enter_context(acl.SealedTree(runtime, sddl=lambda user_sid, is_dir, path: dacl))
            # the declared group alone sees nothing writable: the shape a group-only check accepts
            group_only = acl.sid_rights(runtime, agent_group)
            self.assertEqual([name for name, bit in acl.MODIFY_RIGHTS.items() if group_only & bit], [],
                             "control: the agent group is read-only here, so only the user's own grant can write")
            mask, why = vault.agent_mask(runtime, agent_group)
            self.assertIsNone(why)
            for name, bit in acl.MODIFY_RIGHTS.items():
                self.assertTrue(mask & bit, f"the agent identity holds {name} on the runtime and the boundary would not see it")
            report = vault.boundary(runtime, trusted_owners=(self.owner,), agent_sid=agent_group)
            self.assertFalse(report["ok"], report["findings"])
            self.assertIn("an agent session (the filtered, non-elevated token) may", " ".join(report["findings"]))
            # the same judgement is used for the accepted baseline: an agent user's direct grant is an agent's
            accepted = self.data / "accepted" / "baseline"
            accepted.mkdir(parents=True, exist_ok=True)
            store = f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)(A;OICI;FA;;;{self.service})(A;OICI;FA;;;{self.owner})"
            sealed.enter_context(acl.SealedTree(self.data / "accepted",
                                                sddl=lambda user_sid, is_dir, path: store))
            with mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(self.data / "accepted")}):
                edge = vault.baseline_boundary(self.rules, service_sid=self.service, agent_sid=agent_group)
            self.assertEqual(edge["state"], "broken", edge["findings"])
            self.assertTrue(any("agent session may" in finding for finding in edge["findings"]), edge["findings"])

    def test_a_service_caller_is_refused_rather_than_judged_with_its_own_token(self):
        from tools import cosmos_vault_acl as acl
        self.sealed_installation()
        self.patch_service_caller()
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(self.accepted)}):
            edge = vault.baseline_boundary(self.rules)
        # no finding claims an agent session may change the baseline: the caller's own access is never the agent's
        self.assertNotIn("agent session may", " ".join(edge["findings"]))
        self.assertEqual(edge["state"], "broken")  # fail closed: an undeclared agent identity is not a judged one
        self.assertTrue(any("agent identity must be declared" in finding for finding in edge["findings"]),
                        edge["findings"])

    def test_a_service_caller_judges_the_declared_agent_identity(self):
        from tools import cosmos_vault_acl as acl
        self.sealed_installation()
        agent_group = acl.sid_of(installation.AGENT_GROUP)
        self.patch_service_caller(agent_group)
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(self.accepted)}):
            edge = vault.baseline_boundary(self.rules)
        # the declared identity is the one judged: the service's own write access is not an agent's, and the service's
        # ability to advance is the reason the state is service-writable
        self.assertEqual(edge["state"], "service-writable", edge["findings"])
        self.assertEqual(edge["agent_sid"], agent_group)
        self.assertNotIn("agent session may", " ".join(edge["findings"]))
        # and the boundary of the sealed roots themselves is judged the same way, from a service caller: the service's
        # own write access to the accepted store is never reported as an agent's
        for root in (self.rules, self.accepted):
            report = vault.boundary(root, trusted_owners=(self.owner,), agent_sid=agent_group)
            # The stores deny the agent, but their temporary parent is still this user's writable home. Complete
            # ancestor checks must refuse it; the actual installation uses OS-managed protected ancestors.
            self.assertFalse(report["ok"])
            self.assertTrue(any("above the vault" in finding for finding in report["findings"]))
            self.assertEqual(report["agent_token"], f"agent identity {agent_group}")


class BaselineRecordTests(RulesHomeCase):
    """R03's fail-closed record rules: the baseline the vault reads must be a record the vault owns. A link, a hard link,
    a non-regular file, an unparseable owner approval migrating into an empty chain, and a failed publication each fail
    closed with a clear reason — and never silently start a new chain or destroy the existing bytes."""

    def seed(self) -> Path:
        self.accept(A, approved_by="owner", approved_content=A)
        return vault.baseline_path(self.root)

    def test_a_symlinked_record_is_refused_not_read(self):
        path = self.seed()
        target = self.root.parent / "elsewhere.json"
        shutil.copyfile(path, target)
        path.unlink()
        os.symlink(target, path)
        with self.assertRaises(vault.BaselineError) as refused:
            self.stored()
        self.assertIn("is a link", str(refused.exception))
        # the bytes it points at are never the accepted chain: an acceptance cannot proceed either
        with self.assertRaises(vault.BaselineError):
            self.accept(A_PLUS)
        self.assertTrue(path.is_symlink(), "the link the vault refused is left in place for the owner to repair")

    def test_a_hard_linked_record_is_refused_not_read(self):
        path = self.seed()
        linked = self.root.parent / "hard-link.json"
        os.link(path, linked)
        with self.assertRaises(vault.BaselineError) as refused:
            self.stored()
        self.assertIn("hard-linked", str(refused.exception))

    def test_a_record_replaced_by_a_directory_is_not_a_new_chain(self):
        path = self.seed()
        kept = self.root.parent / "kept.json"
        shutil.copyfile(path, kept)
        path.unlink()
        path.mkdir()  # a replaced record path: fail closed, never a silent new chain
        with self.assertRaises(vault.BaselineError) as refused:
            self.stored()
        self.assertIn("not a regular file", str(refused.exception))
        with self.assertRaises(vault.BaselineError):
            self.accept(A_PLUS)
        # no new chain was written through the path that is not a record, and the bytes it held survive
        self.assertEqual(list(path.iterdir()), [])
        self.assertTrue(kept.is_file())

    def test_an_unwritable_record_path_fails_closed_and_keeps_the_bytes(self):
        path = self.seed()
        before = path.read_bytes()
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IWRITE)
        with self.assertRaises(vault.BaselineError):
            self.accept(A_PLUS)
        self.assertEqual(path.read_bytes(), before)  # the previous baseline is intact

    def test_a_missing_record_is_absent_not_an_error(self):
        """No folder, no record: absent, not an error. That is the only shape that means "nothing was ever accepted"."""
        self.assertFalse(vault.baseline_path(self.root).exists())
        self.assertIsNone(self.stored())
        self.assertEqual(vault.baseline_summary(self.root)["state"], "absent")

    def test_an_unparseable_owner_migration_fails_closed(self):
        """An owner approval whose content is not a profile cannot seed a chain: it fails closed with a clear reason
        instead of crashing inside the comparison (or silently starting a chain from nothing)."""
        with self.assertRaises(vault.BaselineError) as refused:
            vault.acceptance(self.root, A, approved_by="owner", approved_content="not-a-profile")
        self.assertIn("not a profile", str(refused.exception))
        self.assertIsNone(self.stored())
        # the refused migration starts no chain
        self.assertIsNone(self.stored())

    def test_a_migration_weaker_than_the_floor_runs_as_an_override_and_seeds_the_floor(self):
        """The migration path: an empty chain plus the owner's content, and a live profile weaker than it. The first
        owner approval still runs it as an override, and the chain's first link is the floor — never the weaker
        profile — so the chain starts at the strongest content the vault was handed."""
        decision = vault.acceptance(self.root, CUT, approved_by="owner", approved_content=A)
        self.assertTrue(decision["accepted"] and decision["owner_override"], decision)
        self.assertFalse(decision["advanced"], decision)
        stored = self.stored()
        self.assertEqual(stored["chain"], 1)
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(A))
        self.assertIn("never below the migration floor", decision["detail"])


class LegacyRulesMigrationTests(unittest.TestCase):
    """The owner's provisioning step (F-009 packet section 4) with an existing legacy accepted chain. Disposable fixtures:
    a legacy gate home whose chain advanced past the owner's approved content (chain 2, A_PLUS over A), and an empty
    installation whose accepted home is the host's COSMOS_VAULT_ACCEPTED_HOME."""

    REPO = "fixture/repo"

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vault-migration-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.legacy, self.rules, self.accepted = base / "legacy-gate", base / "data" / "rules", base / "data" / "accepted"
        self.legacy.mkdir()
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": ""}):
            vault.advance_baseline(self.legacy, A, by="owner", floor=A)
            vault.advance_baseline(self.legacy, A_PLUS, by="cosmos")  # the chain moved past the owner's content
        approvals = {f"profile:{self.REPO}": {"sha256": vault.profile_sha256(A), "by": "owner"},
                     f"profile_content:{self.REPO}": A,
                     f"{self.REPO}#7": {"sha": "a" * 40, "by": "owner"}, f"{self.REPO}#8": {"sha": "b" * 40, "by": "owner"}}
        (self.legacy / vault.APPROVALS).write_text(json.dumps(approvals, indent=1), encoding="utf-8")
        (self.legacy / vault.HOLDOUT).parent.mkdir(parents=True)
        (self.legacy / vault.HOLDOUT).write_text('[{"case": "private-fixture"}]', encoding="utf-8")
        self.record_sha = hashlib.sha256((self.legacy / vault.BASELINE).read_bytes()).hexdigest()
        self.originals = {p: p.read_bytes() for p in (self.legacy / vault.APPROVALS, self.legacy / vault.HOLDOUT,
                                                      self.legacy / vault.BASELINE)}
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": str(self.accepted)})
        patch.start()
        self.addCleanup(patch.stop)

    def migrate(self, expected="reviewed"):
        return vault.migrate_legacy_rules(self.legacy, self.rules, repo=self.REPO,
                                          expected_baseline_sha256=self.record_sha if expected == "reviewed" else expected)

    def assert_nothing_migrated(self, originals_unchanged=True):
        self.assertFalse((self.rules / vault.APPROVALS).exists())
        self.assertFalse((self.rules / vault.HOLDOUT).exists())
        self.assertFalse((self.accepted / "accepted.json").exists())
        self.assertFalse((self.rules / vault.MIGRATION_MARKER).exists())
        self.assertFalse((self.rules / vault.MIGRATION_RECEIPT).exists())
        if originals_unchanged:
            self.assertEqual({p: p.read_bytes() for p in self.originals}, self.originals, "an original was changed")

    def late_writer(self, write):
        """A writer that bypasses the gate's locks, running once just after the first migrated record is on disk."""
        real, done = vault._fsync_dir, []

        def after_a_copy(path):
            real(path)
            if Path(path) == self.rules and (self.rules / vault.APPROVALS).exists() and not done:
                done.append(True)
                write()

        return mock.patch.object(vault, "_fsync_dir", side_effect=after_a_copy)

    def test_a_late_change_to_any_already_copied_source_is_refused(self):
        changes = {
            "approvals": lambda: (self.legacy / vault.APPROVALS).write_text(json.dumps(
                {**json.loads(self.originals[self.legacy / vault.APPROVALS]), f"{self.REPO}#9": {"sha": "c" * 40}}),
                encoding="utf-8"),
            "holdout": lambda: (self.legacy / vault.HOLDOUT).write_text('[{"case": "changed"}]', encoding="utf-8"),
            "baseline": lambda: (self.legacy / vault.BASELINE).write_bytes(
                self.originals[self.legacy / vault.BASELINE] + b"\n"),
        }
        for name, change in changes.items():
            with self.subTest(source=name):
                with self.late_writer(change), self.assertRaises(vault.MigrationRefused) as refused:
                    self.migrate()
                self.assertIn("changed while the rules were migrated", str(refused.exception))
                self.assert_nothing_migrated(originals_unchanged=False)
                for path, content in self.originals.items():  # restore the fixture for the next source
                    path.write_bytes(content)

    def test_an_accepted_baseline_that_appears_during_migration_is_refused(self):
        record = self.originals.pop(self.legacy / vault.BASELINE)
        (self.legacy / vault.BASELINE).unlink()
        with self.late_writer(lambda: (self.legacy / vault.BASELINE).write_bytes(record)), \
                self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate(expected=None)
        self.assertIn("changed while the rules were migrated", str(refused.exception))
        self.assert_nothing_migrated(originals_unchanged=False)

    def test_the_gates_own_writers_wait_and_a_later_approval_blocks_the_cutover(self):
        finished = threading.Event()

        def approve():
            with vault.locked_approvals(self.legacy) as data:  # the legacy gate's own approval transaction
                data[f"{self.REPO}#10"] = {"sha": "d" * 40, "by": "owner"}
            finished.set()

        def start_writer():
            threading.Thread(target=approve, daemon=True).start()
            self.assertFalse(finished.wait(0.5), "the legacy approval was written while the rules were migrated")

        with self.late_writer(start_writer):
            summary = self.migrate()
        self.assertTrue(finished.wait(10), "the legacy writer never resumed after the migration")
        self.assertEqual(summary["approval_entries"], 4, "the migrated snapshot is the one taken under the locks")
        with self.assertRaises(vault.MigrationRefused) as refused:
            vault.verify_migration(self.legacy, self.rules)
        self.assertIn("changed after the migration (approvals)", str(refused.exception))

    def test_the_cutover_guard_accepts_an_unchanged_migration(self):
        summary = self.migrate()
        self.assertEqual(vault.verify_migration(self.legacy, self.rules), summary)
        self.assertFalse((self.rules / vault.MIGRATION_MARKER).exists())

    def test_the_cutover_guard_refuses_a_changed_migrated_record(self):
        self.migrate()
        (self.accepted / "accepted.json").write_bytes(b"{}")
        with self.assertRaises(vault.MigrationRefused) as refused:
            vault.verify_migration(self.legacy, self.rules)
        self.assertIn("migrated baseline record changed", str(refused.exception))

    def test_a_stored_destination_chain_is_refused_even_without_a_legacy_chain(self):
        (self.legacy / vault.BASELINE).unlink()
        self.originals.pop(self.legacy / vault.BASELINE)
        self.accepted.mkdir(parents=True)
        (self.accepted / "accepted.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate(expected=None)
        self.assertIn("already has", str(refused.exception))
        self.assertEqual((self.accepted / "accepted.json").read_text(encoding="utf-8"), "{}")
        self.assertFalse((self.rules / vault.APPROVALS).exists())

    def test_a_cleanup_that_cannot_remove_a_record_is_reported_not_concealed(self):
        real_fsync, real_unlink = vault._fsync_dir, Path.unlink
        stuck = self.rules / vault.APPROVALS

        def fail_on_the_record(path):
            if Path(path) == self.accepted:
                raise OSError("disk full (fixture)")
            return real_fsync(path)

        def unlink(path, *args, **kwargs):
            if Path(path) == stuck:
                raise PermissionError("held open by another process (fixture)")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(vault, "_fsync_dir", side_effect=fail_on_the_record), \
                mock.patch.object(Path, "unlink", unlink), self.assertRaises(vault.MigrationIncomplete) as incomplete:
            self.migrate()
        self.assertEqual(incomplete.exception.retained, [stuck])
        self.assertIn("do not start the service or cut over", str(incomplete.exception))
        self.assertTrue(stuck.exists(), "the retained record is named, not silently claimed removed")
        with self.assertRaises(vault.MigrationRefused):
            vault.verify_migration(self.legacy, self.rules)
        self.assertEqual({p: p.read_bytes() for p in self.originals}, self.originals)

    def test_a_hard_interruption_is_detected_and_never_overwritten(self):
        # an actual process killed between two records: no exception handler or cleanup runs in it
        script = "\n".join([
            "import os, sys", f"sys.path.insert(0, {str(Path(vault.__file__).resolve().parents[1])!r})",
            "from pathlib import Path", "from tools import cosmos_vault as vault",
            f"os.environ['COSMOS_VAULT_ACCEPTED_HOME'] = {str(self.accepted)!r}",
            "real = vault._fsync_dir",
            "def killed(path):",
            "    real(path)",
            f"    if Path(path) == Path({str(self.rules)!r}) and (Path({str(self.rules)!r}) / 'approvals.json').exists():",
            "        os._exit(9)",
            "vault._fsync_dir = killed",
            f"vault.migrate_legacy_rules(Path({str(self.legacy)!r}), Path({str(self.rules)!r}), repo={self.REPO!r},"
            f" expected_baseline_sha256={self.record_sha!r})"])
        done = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 9, done.stderr)
        self.assertTrue((self.rules / vault.MIGRATION_MARKER).exists(), "the interrupted migration left its marker")
        self.assertTrue((self.rules / vault.APPROVALS).exists())
        self.assertFalse((self.accepted / "accepted.json").exists())
        with self.assertRaises(vault.MigrationRefused) as again:
            self.migrate()
        self.assertIn("did not finish", str(again.exception))
        with self.assertRaises(vault.MigrationRefused) as guard:
            vault.verify_migration(self.legacy, self.rules)
        self.assertIn("did not finish", str(guard.exception))
        self.assertEqual({p: p.read_bytes() for p in self.originals}, self.originals, "an original was changed")

    def test_the_migration_keeps_the_chain_the_approvals_and_the_originals(self):
        summary = self.migrate()
        self.assertEqual((summary["chain"], summary["accepted_sha256"]), (2, vault.profile_sha256(A_PLUS)))
        self.assertEqual(summary["baseline_sha256"], self.record_sha)
        self.assertEqual(summary["approval_entries"], 4)
        for source, target in ((vault.APPROVALS, vault.APPROVALS), (vault.HOLDOUT, vault.HOLDOUT)):
            self.assertEqual((self.rules / target).read_bytes(), (self.legacy / source).read_bytes())
        self.assertEqual((self.accepted / "accepted.json").read_bytes(), self.originals[self.legacy / vault.BASELINE])
        self.assertEqual({p: p.read_bytes() for p in self.originals}, self.originals, "originals are kept as they were")
        stored = vault.read_baseline(self.rules)
        self.assertEqual((stored["chain"], stored["accepted_sha256"]), (2, vault.profile_sha256(A_PLUS)))

    def test_after_migration_a_profile_dropping_an_accepted_check_is_refused(self):
        # the historical procedure copied approvals.json alone: the installation seeded a new chain from the older
        # owner content A, and A (which drops A_PLUS's added check) was accepted. The migrated chain refuses it.
        self.migrate()
        decision = vault.acceptance(self.rules, A, approved_content=A, repo=self.REPO)
        self.assertFalse(decision["accepted"], decision)
        self.assertEqual(vault.read_baseline(self.rules)["chain"], 2, "a refused profile never moves the chain")

    def test_after_migration_an_additive_profile_advances_the_chain(self):
        self.migrate()
        stronger = copy.deepcopy(A_PLUS)
        stronger["required"].append({"name": "more", "always": True, "argv": ["z"]})
        decision = vault.acceptance(self.rules, stronger, approved_content=A, repo=self.REPO)
        self.assertTrue(decision["accepted"] and decision["advanced"], decision)
        self.assertEqual(vault.read_baseline(self.rules)["chain"], 3)

    def test_drift_from_the_reviewed_record_is_refused(self):
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate(expected="0" * 64)
        self.assertIn("drifted since review", str(refused.exception))
        self.assert_nothing_migrated()

    def test_a_record_the_packet_does_not_name_is_refused(self):
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate(expected=None)
        self.assertIn("does not name", str(refused.exception))
        self.assert_nothing_migrated()

    def test_a_named_record_that_is_gone_is_refused(self):
        (self.legacy / vault.BASELINE).unlink()
        self.originals.pop(self.legacy / vault.BASELINE)
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate()
        self.assertIn("has none", str(refused.exception))
        self.assertFalse((self.rules / vault.APPROVALS).exists())

    def test_an_edited_legacy_record_is_refused_even_with_its_own_hash_named(self):
        record = json.loads((self.legacy / vault.BASELINE).read_text(encoding="utf-8"))
        record["accepted"] = A  # the content no longer matches accepted_sha256
        edited = json.dumps(record).encode("utf-8")
        (self.legacy / vault.BASELINE).write_bytes(edited)
        self.originals[self.legacy / vault.BASELINE] = edited
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate(expected=hashlib.sha256(edited).hexdigest())
        self.assertIn("not a valid record", str(refused.exception))
        self.assert_nothing_migrated()

    def test_mismatched_approval_content_is_refused(self):
        approvals = json.loads((self.legacy / vault.APPROVALS).read_text(encoding="utf-8"))
        approvals[f"profile_content:{self.REPO}"] = CUT
        changed_bytes = json.dumps(approvals).encode("utf-8")
        (self.legacy / vault.APPROVALS).write_bytes(changed_bytes)
        self.originals[self.legacy / vault.APPROVALS] = changed_bytes
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate()
        self.assertIn("do not match", str(refused.exception))
        self.assert_nothing_migrated()

    def test_an_existing_installation_record_is_never_overwritten(self):
        self.accepted.mkdir(parents=True)
        (self.accepted / "accepted.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate()
        self.assertIn("already has", str(refused.exception))
        self.assertEqual((self.accepted / "accepted.json").read_text(encoding="utf-8"), "{}")
        self.assertFalse((self.rules / vault.APPROVALS).exists())

    def test_a_failed_copy_leaves_nothing_behind(self):
        real_fsync = vault._fsync_dir
        calls = []

        def fail_on_the_record(path):
            calls.append(path)
            if Path(path) == self.accepted:
                raise OSError("disk full (fixture)")
            return real_fsync(path)

        with mock.patch.object(vault, "_fsync_dir", side_effect=fail_on_the_record):
            with self.assertRaises(OSError):
                self.migrate()
        self.assert_nothing_migrated()

    def test_without_a_legacy_chain_the_owner_content_still_seeds_it(self):
        (self.legacy / vault.BASELINE).unlink()
        summary = self.migrate(expected=None)
        self.assertEqual((summary["chain"], summary["baseline_sha256"]), (0, None))
        self.assertIsNone(vault.read_baseline(self.rules))
        decision = vault.acceptance(self.rules, A, approved_content=A, repo=self.REPO)
        self.assertTrue(decision["accepted"], decision)

    def _override_floor(self):
        def mutate(doc):
            doc["required"][2]["argv"] = ["powershell.exe", "-File", "scripts/demo/m2_new.ps1"]
            doc["required"].append({"name": "added_check", "always": True, "argv": ["python.exe", "-c", "print(1)"]})
        return changed(mutate)

    def _write_override_approvals(self, floor, *, approved_chain=2, by="Harvey"):
        approvals = json.loads((self.legacy / vault.APPROVALS).read_text(encoding="utf-8"))
        entry = {"sha256": vault.profile_sha256(floor), "by": by, "at": "2026-11-22T18:00:00Z"}
        if approved_chain is not None:
            entry["approved_chain"] = approved_chain
        approvals[f"profile:{self.REPO}"] = entry
        approvals[f"profile_content:{self.REPO}"] = floor
        raw = json.dumps(approvals, indent=1).encode("utf-8")
        (self.legacy / vault.APPROVALS).write_bytes(raw)
        self.originals[self.legacy / vault.APPROVALS] = raw

    def test_legacy_override_is_refused_by_default_without_promote_opt_in(self):
        floor = self._override_floor()
        self._write_override_approvals(floor, approved_chain=2, by="Harvey")
        with self.assertRaises(vault.MigrationRefused) as refused:
            self.migrate()
        self.assertIn("weaker than the owner's approved content", str(refused.exception))
        self.assert_nothing_migrated()

    def test_legacy_override_promotion_refuses_stale_missing_or_agent_approval(self):
        floor = self._override_floor()
        for label, chain_val, approver in (
            ("stale_chain", 1, "Harvey"),
            ("missing_chain", None, "Harvey"),
            ("agent_approver", 2, "agent-session"),
            ("cosmos_approver", 2, "cosmos"),
        ):
            with self.subTest(case=label):
                self._write_override_approvals(floor, approved_chain=chain_val, by=approver)
                with self.assertRaises(vault.MigrationRefused):
                    vault.migrate_legacy_rules(self.legacy, self.rules, repo=self.REPO,
                                               expected_baseline_sha256=self.record_sha,
                                               promote_override_chain=True)
                self.assert_nothing_migrated()

    def test_legacy_override_promotion_carries_chain_and_auto_advances_prepared(self):
        floor = self._override_floor()
        self._write_override_approvals(floor, approved_chain=2, by="Harvey")
        summary = vault.migrate_legacy_rules(self.legacy, self.rules, repo=self.REPO,
                                             expected_baseline_sha256=self.record_sha,
                                             promote_override_chain=True)
        self.assertTrue(summary["override_promoted"])
        self.assertEqual(summary["legacy_chain"], 2)
        self.assertEqual(summary["legacy_accepted_sha256"], vault.profile_sha256(A_PLUS))
        self.assertEqual(summary["baseline_sha256"], self.record_sha)
        self.assertEqual((summary["chain"], summary["accepted_sha256"]), (3, vault.profile_sha256(floor)))

        stored = vault.read_baseline(self.rules)
        self.assertEqual(stored["chain"], 3)
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(floor))
        self.assertEqual(stored["previous_sha256"], vault.profile_sha256(A_PLUS))
        self.assertEqual(stored["accepted"], floor)
        self.assertEqual({p: p.read_bytes() for p in self.originals}, self.originals, "originals are kept as they were")
        self.assertEqual(vault.verify_migration(self.legacy, self.rules), summary)

        prepared = copy.deepcopy(floor)
        for step in prepared["required"]:
            if step["argv"][0] == "python.exe":
                step["argv"][0] = "C:/Program Files/Cosmos/runtime/python.exe"
        self.assertNotEqual(vault.profile_sha256(prepared), vault.profile_sha256(floor))
        decision = vault.acceptance(self.rules, prepared, approved_by=None, approved_content=floor, repo=self.REPO)
        self.assertTrue(decision["accepted"] and decision["advanced"], decision)
        self.assertEqual(decision["chain"], 4)
        self.assertEqual(vault.read_baseline(self.rules)["previous_sha256"], vault.profile_sha256(floor))

    def test_cutover_guard_refuses_tampered_promoted_baseline(self):
        floor = self._override_floor()
        self._write_override_approvals(floor, approved_chain=2, by="Harvey")
        vault.migrate_legacy_rules(self.legacy, self.rules, repo=self.REPO,
                                   expected_baseline_sha256=self.record_sha,
                                   promote_override_chain=True)
        tampered = copy.deepcopy(vault.read_baseline(self.rules))
        tampered["accepted"] = A
        tampered["accepted_sha256"] = vault.profile_sha256(A)
        (self.accepted / "accepted.json").write_text(json.dumps(tampered, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        with self.assertRaises(vault.MigrationRefused) as refused:
            vault.verify_migration(self.legacy, self.rules)
        self.assertIn("migrated baseline record changed", str(refused.exception))


class ReplayClock:
    """A clock the test drives: every approval and every chain link it stamps carries the second the test names, so the
    order of two events is explicit instead of depending on how fast this machine happens to be. Both the gate's
    ``approve_profile`` and the vault's chain link stamp themselves through ``time.strftime``, so one patch covers both
    (``gate.time`` and ``vault.time`` are the same module object)."""

    _real = staticmethod(time.strftime)  # the real formatting, kept before any patch is installed

    def __init__(self, start: float = 1_700_000_000.0):
        self.now = start

    def strftime(self, _format: Optional[str] = None, _struct=None) -> str:
        return self._real("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now))

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ApprovalReplayTests(GateRulesHomeCase):
    """R04: an approval is a hash, and only a NEW owner approval may re-run a profile the chain has already moved past.

    The acceptance is decided against the profile the owner approved (content identity), and the approval's timestamp is
    consulted only to prove that the approval is not OLDER than the accepted link. Two events inside one second cannot be
    ordered by the clock, so the clock never decides one: the tie leaves the owner's approval standing, and the chain
    still never lowers. A provably older approval is refused with the same named alternative a first profile gets."""

    def owner_approves(self, profile, by="owner", chain=None):
        """The owner's terminal, exactly as the gate writes it: the approval record carries the accepted generation it
        was approved against (an unstamped approval cannot be bound to a generation, so the fixture would not be
        testing the replay rule at all). ``chain`` forces the generation a fixture needs; None reads the live one."""
        if chain is None:
            chain = (vault.read_baseline(self.root) or {}).get("chain") or 0
        with vault.locked_approvals(self.root) as data:
            data["profile:o/r"] = {"sha256": gate.profile_hash(profile), "by": by,
                                   "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                   "approved_chain": int(chain)}
            data["profile_content:o/r"] = profile

    def test_re_running_an_accepted_profile_needs_a_new_owner_approval(self):
        clock = ReplayClock()
        with mock.patch.object(gate.time, "strftime", new=clock.strftime):
            self.owner_approves(GATE_A)                                   # the owner approves A
            clock.advance(5)                                        # the machine answers a little later
            first, why, record = gate.try_auto_approve("o/r", GATE_A_PLUS)  # automatic A+: the chain advances
            self.assertTrue(first, why)
            self.assertTrue(record["advanced"])
            self.assertEqual(record["chain"], 1)
            # A again, with no new owner approval: the approval predates the accepted link
            again, why_again, again_decision = gate.try_auto_approve("o/r", GATE_A)
        self.assertFalse(again, why_again)
        self.assertIsNone(again_decision)
        stored = self.stored()
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(GATE_A_PLUS))
        self.assertEqual(stored["chain"], 1)  # the chain never lowered and never moved
        # the refusal names the replay, with the named alternative the owner's terminal provides
        self.assertTrue(any("so a NEW owner approval is required" in reason["reason"] for reason in why_again), why_again)
        self.assertTrue(any("keep it; add its replacement as a new check first" in reason["alternative"]
                            for reason in why_again), why_again)

    def test_a_same_second_replay_is_refused_by_generation_not_by_the_clock(self):
        """R04's core: authority is bound to the repository and the accepted generation, never to a wall clock. The
        owner's approval of A and the chain's advance to A+ share the SAME second, and A again with that approval is
        refused — a seconds-only comparison cannot order two events inside one second, so the generation decides."""
        clock = ReplayClock()  # one clock, never advanced: approval and link share a second exactly
        with mock.patch.object(gate.time, "strftime", new=clock.strftime):
            self.owner_approves(GATE_A, chain=0)                     # the owner approves A against the empty chain
            first, why, record = gate.try_auto_approve("o/r", GATE_A_PLUS)  # automatic A+, in the SAME second
            self.assertTrue(first, why)
            self.assertEqual(record["chain"], 1)
            again, why_again, _decision = gate.try_auto_approve("o/r", GATE_A)  # A again: no new approval
        self.assertFalse(again, why_again)
        self.assertTrue(any("NEW owner approval is required" in reason["reason"] for reason in why_again), why_again)
        stored = self.stored()
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(GATE_A_PLUS))
        self.assertEqual(stored["chain"], 1)
        # and a fresh approval of the same profile, against the current generation, runs it as an override
        clock.advance(30)
        self.owner_approves(GATE_A)  # a NEW approval, against chain 1
        with mock.patch.object(gate.time, "strftime", new=clock.strftime):
            override, why_override, decision = gate.try_auto_approve("o/r", GATE_A)
        self.assertTrue(override, why_override)
        self.assertTrue(decision["owner_override"])
        self.assertEqual(self.stored()["chain"], 1)

    def test_concurrent_approvals_through_the_real_command_all_survive(self):
        """R05 at the command's entry point: two terminals approving two different profiles at the same moment both
        survive, and a reader never sees half a record (the write is one locked, atomic transaction)."""
        errors: list[str] = []
        profiles = [GATE_A, GATE_A_PLUS]

        def approve(index: int) -> None:
            try:
                gate.approve_profile("owner/repo", gate.profile_hash(profiles[index]), f"owner-{index}",
                                     content=profiles[index])
            except BaseException as exc:  # a lost approval is a collected failure, never a silent drop
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=approve, args=(index,)) for index in range(2)]
        for one in threads:
            one.start()
        for one in threads:
            one.join(timeout=60)
        self.assertEqual(errors, [])
        data = vault.read_approvals(self.root)
        self.assertEqual(data["profile:owner/repo"]["by"].startswith("owner-"), True)
        self.assertEqual(data["profile_content:owner/repo"] in profiles, True)

    def test_a_failed_publication_preserves_the_previous_record(self):
        """R03: an acceptance that cannot be written is not an acceptance, and the bytes the chain already had stay
        exactly as they were - a torn write never leaves a half record behind."""
        first = self.accept(A, approved_by="owner", approved_content=A)
        self.assertTrue(first["accepted"])
        before = vault.baseline_path(self.root).read_bytes()
        with mock.patch.object(vault, "_write_json_atomic", side_effect=OSError("the disk refused the replace")):
            with self.assertRaises(vault.BaselineError):
                self.accept(A_PLUS, approved_by="owner", approved_content=A)
        self.assertEqual(vault.baseline_path(self.root).read_bytes(), before)
        self.assertEqual(vault.read_baseline(self.root)["chain"], 1)

    def test_an_unwritable_record_path_is_an_acceptance_that_fails_closed(self):
        """The same rule one layer out: the record's own directory refusing the write fails the acceptance, and the
        stored link is unchanged."""
        self.accept(A, approved_by="owner", approved_content=A)
        before = vault.baseline_path(self.root).read_bytes()
        directory = vault.baseline_path(self.root).parent
        with mock.patch.object(vault, "_fsync_dir", side_effect=None):
            real_replace = os.replace
            with mock.patch("tools.cosmos_vault.os.replace", side_effect=OSError("denied")):
                with self.assertRaises(vault.BaselineError):
                    self.accept(A_PLUS, approved_by="owner", approved_content=A)
        self.assertEqual(vault.baseline_path(self.root).read_bytes(), before)

    def test_a_directory_record_is_not_a_new_chain(self):
        """R03: a record path occupied by a directory (or a dangling link) fails closed - it is never read as an absent
        baseline, because a replaced record path is exactly the bypass this closes."""
        path = vault.baseline_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.mkdir()
        with self.assertRaises(vault.BaselineError):
            vault.read_baseline(self.root)
        # and a dangling link at the record path is the same refusal
        path.rmdir()
        os.symlink(self.root / "nowhere.json", path)
        with self.assertRaises(vault.BaselineError):
            vault.read_baseline(self.root)

    def test_an_approval_signed_for_another_repository_never_refreshes_this_one(self):
        """R04's repository binding: an approval of the SAME profile signed for repo B at a NEWER generation must not
        refresh repo A's authority. The fixture control reproduced exactly this — a repo-A approval at generation 1, a
        repo-B approval at generation 3, an accepted chain at 3: freshness reported 0 (fresh) instead of 2 (a replay)."""
        with mock.patch.object(gate.time, "strftime", return_value="2026-01-01T00:00:00Z"):
            self.owner_approves(GATE_A, chain=0)   # the owner approves the first profile against an empty chain
            first, why, record = gate.try_auto_approve("o/r", GATE_A)
            self.assertTrue(first, why)
            self.assertEqual(record["chain"], 1)   # the owner's approval writes the first link
            self.owner_approves(GATE_A, chain=1)   # a NEW approval at the generation the chain has reached
            # the SAME profile approved for another repository, at a newer generation
            with vault.locked_approvals(self.root) as data:
                data["profile:o/other"] = {"sha256": gate.profile_hash(GATE_A), "by": "owner",
                                           "approved_chain": 3,
                                           "at": "2026-01-01T00:00:01Z"}
            stronger = json.loads(json.dumps(GATE_A))
            stronger["budget_seconds"] = 7200  # STRONGER than the accepted one
            stronger["required"].append({"name": "one more check", "always": True, "argv": ["true"]})
            accepted, why, record = gate.try_auto_approve("o/r", stronger)
            self.assertTrue(accepted, why)
            self.assertEqual(record["chain"], 2)   # repo A's chain reaches generation 2
            stale, why_stale, _record = gate.try_auto_approve("o/r", GATE_A)
            self.assertFalse(stale, why_stale)
        # the generation the vault reports for THIS repository ignores the other repository's record
        generation = vault.approval_generation(self.root, GATE_A, 2, repo="o/r")
        self.assertEqual(generation, 1, "repo A's approval is one generation behind its own chain")
        # the chain never lowered, and the profile was not replayed
        stored = self.stored()
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(stronger))
        self.assertEqual(stored["chain"], 2)
        # the stale replay is refused through the acceptance too, with the named alternative
        self.assertTrue(any("NEW owner approval is required" in reason["reason"] for reason in why_stale), why_stale)
        # and a caller that names no repository sees the union (the legacy direct call), which is why the repository is
        # always named through the real acceptance path
        self.assertEqual(vault.approval_generation(self.root, GATE_A, 2), 0)

    def test_a_fresh_owner_approval_runs_it_as_an_override_without_lowering_the_chain(self):
        clock = ReplayClock()
        with mock.patch.object(gate.time, "strftime", new=clock.strftime):
            self.owner_approves(GATE_A)
            clock.advance(5)
            accepted, why, record = gate.try_auto_approve("o/r", GATE_A_PLUS)
            self.assertTrue(accepted, why)
            self.assertTrue(record["advanced"])
            clock.advance(5)
            self.owner_approves(GATE_A)  # a NEW owner approval of the older profile
            again, why, decision = gate.try_auto_approve("o/r", GATE_A)
        self.assertTrue(again, why)
        self.assertTrue(decision["owner_override"], decision)
        self.assertFalse(decision["advanced"], decision)
        self.assertIn("stays at chain", decision["detail"])
        self.assertIn("never lowers the stored chain", decision["detail"])
        self.assertEqual(decision["chain"], 1)
        stored = self.stored()
        self.assertEqual(stored["chain"], 1)
        self.assertEqual(stored["accepted_sha256"], vault.profile_sha256(GATE_A_PLUS))
        # and the gate reports the override as an approval that ran, not as an acceptance that advanced the baseline
        _sha, approved, _problems, refusals, _state = gate.profile_stage("o/r", GATE_A, dry_run=False)
        self.assertTrue(approved, refusals)
        self.assertEqual(self.stored()["accepted_sha256"], vault.profile_sha256(GATE_A_PLUS))
        self.assertEqual(self.stored()["chain"], 1)

    def test_a_same_second_approval_and_acceptance_are_decided_by_the_profile_not_the_clock(self):
        """The same-second case: the owner's approval and the chain's link share a second, so no clock can order them.
        The decision is then the content — the not-weaker acceptance advances the chain exactly as it would a second
        later, a fresh override still runs, and the chain never lowers."""
        clock = ReplayClock()
        with mock.patch.object(gate.time, "strftime", new=clock.strftime):
            self.owner_approves(GATE_A)
            first, why, record = gate.try_auto_approve("o/r", GATE_A)  # the first profile: the owner's approval is the link
            self.assertTrue(first, why)
            self.assertTrue(record["advanced"])
            self.assertEqual(self.stored()["by"], "owner")
            again, why, record = gate.try_auto_approve("o/r", GATE_A_PLUS)  # automatic A+, the same second
            self.assertTrue(again, why)
            self.assertTrue(record["advanced"])
            self.assertEqual(self.stored()["chain"], 2)
            self.owner_approves(GATE_A)  # the owner re-approves A in the same second
            last, why, decision = gate.try_auto_approve("o/r", GATE_A)
        self.assertTrue(last, why)
        self.assertTrue(decision["owner_override"], decision)
        self.assertFalse(decision["advanced"], decision)
        self.assertEqual(self.stored()["chain"], 2)  # the chain did not move on an override
        self.assertEqual(self.stored()["accepted_sha256"], vault.profile_sha256(GATE_A_PLUS))
        # the weaker profile without any owner approval is still refused in that same second
        with mock.patch.object(gate.time, "strftime", new=clock.strftime):
            refused, why_refused, _decision = gate.try_auto_approve("o/r", GATE_CUT)
        self.assertFalse(refused, why_refused)
        self.assertTrue(any("budget was cut" in reason["reason"] for reason in why_refused), why_refused)


class BaselineTransactionTests(GateRulesHomeCase):
    """R05: the acceptance writes (the baseline and the owner's approvals) are locked and atomic. Concurrent approvals are
    all preserved, unrelated records survive, and the trusted service never acquires owner-approval write authority."""

    def approvals_path(self) -> Path:
        return vault.approvals_path(self.root)

    def write_records(self, **records) -> None:
        with vault.locked_approvals(self.root) as data:
            data.update(records)

    def test_concurrent_approvals_are_all_preserved(self):
        errors: list[str] = []
        outcomes: dict[int, str] = {}

        def approve(index: int) -> None:
            try:
                self.write_records(**{f"profile:o/r{index}": {"sha256": vault.profile_sha256(A), "by": "owner",
                                                              "at": f"at{index}"}})
                outcomes[index] = "written"
            except BaseException as exc:  # a lost approval is a collected failure, never a silent drop
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=approve, args=(index,)) for index in range(8)]
        for one in threads:
            one.start()
        for one in threads:
            one.join(timeout=60)
        self.assertEqual(errors, [])
        self.assertTrue(all(not one.is_alive() for one in threads), "an approval writer did not complete")
        self.assertEqual(sorted(outcomes), list(range(8)))
        data = vault.read_approvals(self.root)
        self.assertEqual(len([key for key in data if key.startswith("profile:o/r")]), 8)
        self.assertEqual(data["profile:o/r7"]["at"], "at7")

    @unittest.skipUnless(os.name == "nt", "the Windows CRT lock-retry cadence is what this control pins")
    def test_eight_approval_writers_hand_the_section_over_without_second_long_queues(self):
        """The reproduced R05 weakness: on Windows the CRT retries ``LK_LOCK`` once a second and gives up after ten, so
        eight writers that relied on the file lock alone took seven seconds to serialise and one more slow hold made a
        writer fail with EACCES although none was slow. The in-process mutex hands the section over immediately; the
        file lock still excludes other processes. The bound is wide (5 s against ~7 s before, ~0.05 s now)."""
        errors: list[str] = []

        def approve(index: int) -> None:
            try:
                self.write_records(**{f"profile:o/fast{index}": {"sha256": vault.profile_sha256(A), "by": "owner"}})
            except BaseException as exc:  # a lost approval is a collected failure, never a silent drop
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=approve, args=(index,)) for index in range(8)]
        started = time.monotonic()
        for one in threads:
            one.start()
        for one in threads:
            one.join(timeout=30)
        elapsed = time.monotonic() - started
        self.assertEqual(errors, [])
        self.assertTrue(all(not one.is_alive() for one in threads), "an approval writer did not complete")
        self.assertLess(elapsed, 5.0, f"writers queued {elapsed:.1f}s on the CRT retry cadence")
        data = vault.read_approvals(self.root)
        self.assertEqual(len([key for key in data if key.startswith("profile:o/fast")]), 8)

    @unittest.skipUnless(os.name == "nt", "Windows only: os.replace raises PermissionError over a held-open handle")
    def test_atomic_replace_retries_while_a_read_handle_is_open(self):
        """A concurrent lock-free read holds the approvals file open while _write_json_atomic renames over it. On main
        os.replace raises PermissionError and the approval write is lost; on this branch the replace retries until the
        handle is released, so the write finishes and the file holds the new content."""
        path = self.approvals_path()
        path.write_text("{}", encoding="utf-8", newline="\n")

        finished: dict[str, str] = {}

        def hold_read() -> None:
            # keep a read handle open for about 0.2 s while the writer replaces
            with open(path, "r", encoding="utf-8") as handle:
                time.sleep(0.2)
            finished["reader_done"] = "yes"

        def write_replace() -> None:
            try:
                vault._write_json_atomic(path, {"profile:o/x": {"sha256": vault.profile_sha256(A),
                                                               "by": "owner"}})
                finished["writer_ok"] = "yes"
            except BaseException as exc:  # PermissionError on main is the regression
                finished["writer_error"] = f"{type(exc).__name__}: {exc}"

        reader = threading.Thread(target=hold_read)
        writer = threading.Thread(target=write_replace)
        reader.start()
        writer.start()
        reader.join(timeout=10)
        writer.join(timeout=10)

        self.assertFalse(finished.get("writer_error"), finished.get("writer_error"))
        self.assertTrue(finished.get("writer_ok"))
        self.assertTrue(finished.get("reader_done"))
        data = vault.read_approvals(self.root)
        self.assertEqual(data, {"profile:o/x": {"sha256": vault.profile_sha256(A), "by": "owner"}})

    def test_unrelated_records_survive_a_concurrent_approval_and_an_acceptance(self):
        self.write_records(**{"profile:o/other": {"sha256": "other-sha"}, "profile_content:o/other": A,
                              "repo#1": {"sha": "head-sha", "by": "owner"}})
        before = self.approvals_path().read_bytes()
        errors: list[str] = []

        def approve(index: int) -> None:
            try:
                self.write_records(**{f"profile:o/r{index}": {"sha256": vault.profile_sha256(A), "by": "owner"}})
            except BaseException as exc:
                errors.append(f"{type(exc).__name__}: {exc}")

        def accept(index: int) -> None:
            try:
                vault.acceptance(self.root, A_PLUS if index % 2 else OTHER_PLUS, approved_by="owner",
                                 approved_content=A if index % 2 else OTHER_PLUS)
            except BaseException as exc:
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=approve, args=(index,)) for index in range(4)]
        threads += [threading.Thread(target=accept, args=(index,)) for index in range(4)]
        for one in threads:
            one.start()
        for one in threads:
            one.join(timeout=60)
        self.assertEqual(errors, [])
        data = vault.read_approvals(self.root)
        self.assertEqual(data["profile:o/other"], {"sha256": "other-sha"})  # an unrelated repo's record survives
        self.assertEqual(data["profile_content:o/other"], A)
        self.assertEqual(data["repo#1"], {"sha": "head-sha", "by": "owner"})
        self.assertEqual(len([key for key in data if key.startswith("profile:o/r")]), 4)
        self.assertNotEqual(self.approvals_path().read_bytes(), before)  # the new approvals are in the same record
        record = self.stored()
        self.assertIn(record["accepted_sha256"], {vault.profile_sha256(A_PLUS), vault.profile_sha256(OTHER_PLUS)})
        self.assertEqual(record["chain"], 1)  # one chain link, whichever acceptance won the race

    def test_a_failed_approval_write_writes_nothing(self):
        self.approvals_path().write_text("{}", encoding="utf-8")
        before = self.approvals_path().read_bytes()
        with self.assertRaises(RuntimeError):
            with vault.locked_approvals(self.root) as data:
                data["profile:o/r"] = {"sha256": "x"}
                raise RuntimeError("the owner's terminal refused")
        self.assertEqual(self.approvals_path().read_bytes(), before)

    def test_the_acceptance_path_the_service_runs_never_writes_the_approvals(self):
        """R05: the trusted service advances the accepted baseline; it never writes an owner approval. The acceptance
        path (``vault.acceptance``, which ``gate.try_auto_approve`` runs) touches no approval record, in every branch
        it can take — an automatic acceptance, a refusal, and an owner override that runs."""
        # a CURRENT-generation approval: the record carries the chain it was approved against, so the override below is
        # fresh authority rather than a replay (a generation-less record is stale by rule (R04))
        decision = vault.acceptance(self.root, SOFT, approved_by="owner", approved_content=SOFT)
        self.assertTrue(decision["accepted"] and decision["advanced"], decision)
        chain = self.stored()["chain"]
        with vault.locked_approvals(self.root) as data:
            data["profile:o/r"] = {"sha256": gate.profile_hash(SOFT), "by": "owner", "approved_chain": chain,
                                   "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            data["profile_content:o/r"] = SOFT
        before = self.approvals_path().read_bytes()
        decision = vault.acceptance(self.root, SOFT_PLUS, approved_content=SOFT, repo="o/r")
        self.assertTrue(decision["accepted"], decision)
        self.assertTrue(decision["advanced"])
        self.assertEqual(self.approvals_path().read_bytes(), before)
        self.assertEqual(vault.read_approvals(self.root), json.loads(before.decode("utf-8")))
        cut = relaxed()
        cut["budget_seconds"] = 60
        refused, why, _record = gate.try_auto_approve("o/r", cut)  # a refusal, through the same path
        self.assertFalse(refused, why)
        self.assertEqual(self.approvals_path().read_bytes(), before)
        # a stale record is refused: the approval predates the generation the chain has reached
        stale, why_stale, _record = gate.try_auto_approve("o/r", SOFT)
        self.assertFalse(stale, why_stale)
        self.assertTrue(any("NEW owner approval is required" in reason["reason"] for reason in why_stale), why_stale)
        # a FRESH approval of the current chain runs the weaker profile as an override (owner authority, not a replay)
        gate.approve_profile("o/r", gate.profile_hash(SOFT), "owner", content=SOFT)
        after_approval = self.approvals_path().read_bytes()
        with mock.patch.object(gate, "approve_profile", side_effect=AssertionError("the service approved a profile")):
            override, why_override, decision = gate.try_auto_approve("o/r", SOFT)
        self.assertTrue(override, why_override)
        self.assertTrue(decision["owner_override"], decision)
        self.assertFalse(decision["advanced"], decision)
        # the service's acceptance path itself still wrote no approval
        self.assertEqual(self.approvals_path().read_bytes(), after_approval)

    def test_the_approvals_record_is_the_gate_s_own_path(self):
        """One record, one path: the gate's approvals_file() and the vault's transaction use the same file, so the lock
        above covers every writer the gate has."""
        with mock.patch.dict(os.environ, isolated_gate_env(self.root, COSMOS_VAULT_HOME="")):
            self.assertEqual(gate.approvals_file(), vault.approvals_path(self.root))
            self.assertEqual(gate.rules_home(), self.root)


class ProfileStageMutationTests(GateRulesHomeCase):
    """R03: a dry run and a refused profile never mutate the authority records (the approvals, the override ledger and the
    accepted baseline), whatever the profile's shape."""

    def approvals(self) -> Path:
        return gate.approvals_file()

    def test_a_dry_run_leaves_every_authority_record_unchanged(self):
        self.accept(SOFT, approved_by="owner", approved_content=SOFT)
        with vault.locked_approvals(self.root) as data:
            data["profile:o/r"] = {"sha256": gate.profile_hash(SOFT_PLUS), "by": "owner"}
            data["profile_content:o/r"] = SOFT_PLUS
            data["repo#1"] = {"sha": "head-sha", "by": "owner"}  # an unrelated record a dry run must not drop
        overrides = self.root / vault.OVERRIDES
        overrides.mkdir(exist_ok=True)
        ledger = overrides / "override-ledger.jsonl"
        ledger.write_text('{"proposal": "pending"}\n', encoding="utf-8")
        approvals_before = self.approvals().read_bytes()
        ledger_before = ledger.read_bytes()
        baseline_before = vault.baseline_path(self.root).read_bytes()
        _sha, approved, problems, refusals, state = gate.profile_stage("o/r", SOFT_PLUS, dry_run=True)
        self.assertTrue(approved, refusals)  # the dry run REPORTs the owner's approval...
        self.assertEqual(self.approvals().read_bytes(), approvals_before)  # ...and writes nothing for it
        self.assertEqual(ledger.read_bytes(), ledger_before)
        self.assertEqual(vault.baseline_path(self.root).read_bytes(), baseline_before)
        self.assertEqual(self.stored()["chain"], 1)  # the dry run advanced nothing
        self.assertEqual(vault.read_approvals(self.root)["repo#1"], {"sha": "head-sha", "by": "owner"})

    def test_a_refused_profile_mutates_nothing(self):
        self.accept(SOFT, approved_by="owner", approved_content=SOFT)
        cut = relaxed()
        cut["budget_seconds"] = 60
        with vault.locked_approvals(self.root) as data:
            # the owner's record names a DIFFERENT profile, so the cut budget is refused rather than approved
            data["profile:o/r"] = {"sha256": gate.profile_hash(SOFT_PLUS), "by": "owner"}
            data["profile_content:o/r"] = SOFT_PLUS
            data["repo#1"] = {"sha": "head-sha", "by": "owner"}
        approvals_before = self.approvals().read_bytes()
        baseline_before = vault.baseline_path(self.root).read_bytes()
        _sha, approved, _problems, refusals, _state = gate.profile_stage("o/r", cut, dry_run=False)
        self.assertFalse(approved)
        self.assertTrue(any("budget" in reason for reason in refusals), refusals)
        self.assertEqual(self.approvals().read_bytes(), approvals_before)
        self.assertEqual(vault.baseline_path(self.root).read_bytes(), baseline_before)
        self.assertEqual(self.stored()["accepted_sha256"], vault.profile_sha256(SOFT))
        self.assertEqual(self.stored()["chain"], 1)
        self.assertEqual(vault.read_approvals(self.root)["repo#1"], {"sha": "head-sha", "by": "owner"})


class ApprovalsRecordTests(unittest.TestCase):
    """The owner's approval record is read fail-closed too (R03/R05): a link or a half-written file is an error, never an
    empty set of approvals."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vault-approvals-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "rules"
        self.root.mkdir()
        patch = mock.patch.dict(os.environ, {"COSMOS_VAULT_ACCEPTED_HOME": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_missing_record_is_no_approvals(self):
        self.assertEqual(vault.read_approvals(self.root), {})

    def test_a_symlinked_approvals_record_is_an_error_not_empty(self):
        vault.approvals_path(self.root).write_text("{}", encoding="utf-8")
        target = self.root.parent / "approvals-target.json"
        shutil.copyfile(vault.approvals_path(self.root), target)
        vault.approvals_path(self.root).unlink()
        os.symlink(target, vault.approvals_path(self.root))
        with self.assertRaises(vault.ApprovalRecordError) as refused:
            vault.read_approvals(self.root)
        self.assertIn("is a link", str(refused.exception))

    def test_a_malformed_approvals_record_is_an_error_not_empty(self):
        vault.approvals_path(self.root).write_text("{ not json", encoding="utf-8")
        with self.assertRaises(vault.ApprovalRecordError):
            vault.read_approvals(self.root)

    def test_a_non_object_approvals_record_is_an_error(self):
        vault.approvals_path(self.root).write_text("[]", encoding="utf-8")
        with self.assertRaises(vault.ApprovalRecordError):
            vault.read_approvals(self.root)

    def test_the_lock_survives_a_crashed_writer(self):
        """The OS drops an advisory lock with the handle, so a crashed approval writer never leaves the record locked."""
        with vault.locked_approvals(self.root) as data:
            data["profile:o/r"] = {"sha256": "one"}
        lock = vault.approvals_lock_path(self.root)
        self.assertTrue(lock.is_file())
        with vault.locked_approvals(self.root) as data:  # a second writer acquires it again
            data["profile:o/r2"] = {"sha256": "two"}
        self.assertEqual(sorted(vault.read_approvals(self.root)), ["profile:o/r", "profile:o/r2"])
        self.assertIsNone(vault.record_problem(vault.approvals_path(self.root)))
        # and the gate's own writers use the same file, through the gate's own path resolution
        with mock.patch.dict(os.environ, isolated_gate_env(self.root, COSMOS_VAULT_HOME="")):
            self.assertEqual(gate.approvals_file(), vault.approvals_path(self.root))
            gate.approve_profile("o/r", "sha", "owner", content=A)
            self.assertEqual(vault.read_approvals(self.root)["profile:o/r"]["by"], "owner")


class TestOfflineProofInputs(unittest.TestCase):
    """F-009: demo:vault_bundle_offline is the cheap, real proof of the reviewed offline-inputs contract.
    demo:vault_bundle above remains the full 300 s offline build; this check verifies the durable manifest, its
    wheel hashes, the offline build backend and the fail-closed behaviour in 12–16 s on the same path filter."""

    MANIFEST_SHA256 = "ed1c21e9f92104b6aa43db2fe4b631f3e0b55a440b0c8a47db3eb79a7ad9f2ab"
    MANIFEST = Path.home() / ".cosmos" / "gate" / "proof-inputs" / "af1ea51" / "cosmos-vault-proof.json"
    REPO = Path(__file__).resolve().parents[2]

    def _steps(self):
        return {s["name"]: s for s in gate_service.strict_profile()["required"]}

    def test_offline_check_runs_the_reviewed_inputs_module(self):
        """The _offline step must name the vault module, and the full build must stay pinned to the durable inputs.

        It deliberately does NOT name TestOfflineProofInputs: the gate judges an exact head SHA, so #497 and #502
        (frozen before that class existed) must still be able to run this check from their own module contents.
        """
        steps = self._steps()
        offline = " ".join(str(x) for x in steps["demo:vault_bundle_offline"]["argv"])
        self.assertIn("runtime.tests.test_cosmos_vault", offline)
        self.assertNotIn("TestOfflineProofInputs", offline)
        self.assertIn("-m", offline.split())
        self.assertIn("unittest", offline.split())
        full = [str(x) for x in steps["demo:vault_bundle"]["argv"]]
        self.assertIn(str(self.MANIFEST), full)
        self.assertIn(self.MANIFEST_SHA256, full)

    @unittest.skipUnless(MANIFEST.is_file(), "the durable reviewed manifest lives only on the gate host")
    def test_reviewed_manifest_contract(self):
        """proof_inputs() accepts the signed-off manifest: every wheel hash, the build backend and pinned psutil."""
        resolved = bundler.proof_inputs(self.MANIFEST, self.MANIFEST_SHA256)
        self.assertEqual(resolved["manifest_sha256"], self.MANIFEST_SHA256)
        self.assertEqual(len(resolved["wheels"]), 15)
        names = [w.name.lower() for w in resolved["wheels"]]
        for package in ("pip", "setuptools", "wheel"):
            self.assertTrue(any(n.startswith(package + "-") for n in names), f"missing offline build backend: {package}")
        self.assertTrue(any(n.startswith("psutil-7.2.2-") for n in names),
                        "psutil==7.2.2 must be pinned for protected owner cwd inspection")

    def test_no_argument_demo_fails_closed(self):
        """With no reviewed inputs supplied the demo exits 2 in 12–16 s instead of silently discovering wheels."""
        env = dict(os.environ)
        for key in ("COSMOS_VAULT_PROOF_INPUTS", "COSMOS_VAULT_PROOF_INPUTS_SHA256", "COSMOS_VAULT_REQUIRED_PROTOCOL"):
            env.pop(key, None)
        done = subprocess.run([sys.executable, "scripts/demo/vault_bundle.py"], cwd=str(self.REPO), env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("no wheels: pass --wheels <dir>", done.stdout + done.stderr)


class ServiceOwnerRightsBoundaryTests(unittest.TestCase):
    """Regression coverage for Python 3.14 mkdtemp(0o700) dirs under service scratch & transient cleanup."""

    @unittest.skipUnless(os.name == "nt", "Windows DACL OWNER RIGHTS (S-1-3-4)")
    def test_service_can_read_respects_owner_rights_only_when_service_owns_without_deny(self):
        from tools import cosmos_vault_acl as acl

        owner = acl.current_user_sid()
        svc = "S-1-5-80-1363940449-3486110867-128382994-1921153493-190021287"
        with tempfile.TemporaryDirectory(prefix="cosmos-svc-ow-") as tmp:
            root = Path(tmp)
            anchor = root
            scratch = root / "scratch"
            job = scratch / "cosmos-gate-job-py314"
            job.mkdir(parents=True)
            other = "S-1-5-80-999-888-777"
            agent_sid = acl.sid_of("BUILTIN\\Users")

            # Case 1: scratch has explicit service FA; child job has Python 3.14 0o700 DACL O:<service> D:P(...SY)(...BA)(...OW)
            def sddl_service_owned(_user_sid, _is_dir, path):
                if Path(path) == scratch:
                    return f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)(A;OICI;FA;;;{svc})"
                return "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)"

            with acl.SealedTree(scratch, user_sid=owner, sddl=sddl_service_owned), \
                 mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": svc, "COSMOS_VAULT_AGENT_SID": agent_sid}), \
                 mock.patch.object(vault, "_objects", return_value=[scratch, job]), \
                 mock.patch.object(vault, "agent_mask", return_value=(0, None)), \
                 mock.patch.object(acl, "owner_sid", return_value=svc):
                self.assertTrue(acl.service_can_read(job, svc, svc))
                report = vault.boundary(scratch, (*vault.trusted_owner_sids(), svc), anchor, shallow=True,
                                        agent_sid=agent_sid, transient_children=True)
                self.assertTrue(report["ok"], report)

            # Case 2 (fail-closed): OWNER RIGHTS holds RC only (not FILE_READ_DATA)
            def sddl_rc_only(_user_sid, _is_dir, _path):
                return "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)"

            def sddl_rc_only_testable(_user_sid, _is_dir, _path):
                return f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{owner})(A;OICI;RC;;;OW)"

            with acl.SealedTree(scratch, user_sid=owner, sddl=sddl_rc_only):
                self.assertFalse(acl.service_can_read(job, svc, svc))

            with acl.SealedTree(scratch, user_sid=owner, sddl=sddl_rc_only_testable), \
                 mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": svc, "COSMOS_VAULT_AGENT_SID": agent_sid}), \
                 mock.patch.object(vault, "_objects", return_value=[scratch, job]), \
                 mock.patch.object(vault, "agent_mask", return_value=(0, None)), \
                 mock.patch.object(acl, "owner_sid", return_value=svc):
                self.assertFalse(acl.service_can_read(job, svc, svc))
                report = vault.boundary(scratch, (*vault.trusted_owner_sids(), svc), anchor, shallow=True,
                                        agent_sid=agent_sid, transient_children=True)
                self.assertFalse(report["ok"])
                self.assertTrue(any("cannot read it" in f for f in report["findings"]), report["findings"])

            # Case 3 (fail-closed): OW has FA, but service does NOT own the object
            with acl.SealedTree(scratch, user_sid=owner, sddl=sddl_service_owned):
                self.assertFalse(acl.service_can_read(job, other, svc))

            # Case 4 (fail-closed): explicit DENY overrides OW even when service owns it (including SDDL alias WD)
            def sddl_denied(_user_sid, _is_dir, _path):
                return f"D:P(D;OICI;FR;;;{svc})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)"

            def sddl_denied_wd(_user_sid, _is_dir, _path):
                return "D:P(D;OICI;0x1;;;WD)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)"

            with acl.SealedTree(scratch, user_sid=owner, sddl=sddl_denied):
                self.assertFalse(acl.service_can_read(job, svc, svc))
            with acl.SealedTree(scratch, user_sid=owner, sddl=sddl_denied_wd):
                self.assertFalse(acl.service_can_read(job, svc, svc))
            with mock.patch.object(acl, "sddl", return_value=f"O:{svc}D:P(OD;OICI;FR;;;WD)(A;OICI;FA;;;OW)"), \
                 mock.patch.object(acl, "sid_rights", side_effect=[0, acl.FILE_READ_DATA]):
                self.assertFalse(acl.service_can_read(job, svc, svc))

    @unittest.skipUnless(os.name == "nt", "Windows boundary scan")
    def test_transient_children_ignores_vanished_scratch_child_while_non_transient_fails(self):
        from tools import cosmos_vault_acl as acl

        owner = acl.current_user_sid()
        agent_sid = acl.sid_of("BUILTIN\\Users")
        with tempfile.TemporaryDirectory(prefix="cosmos-vanished-") as tmp:
            root = Path(tmp)
            scratch = root / "scratch"
            vanished = scratch / "cosmos-gate-job-gone"
            scratch.mkdir()

            with mock.patch.object(vault, "_objects", return_value=[scratch, vanished]), \
                 mock.patch.dict(os.environ, {"COSMOS_VAULT_SERVICE_SID": owner, "COSMOS_VAULT_AGENT_SID": agent_sid}):
                def seal_only(p):
                    return f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{owner})"
                with acl.SealedTree(scratch, user_sid=owner, sddl=lambda u, d, p: seal_only(p)), \
                     mock.patch.object(vault, "agent_mask", return_value=(0, None)):
                    ok_report = vault.boundary(scratch, (*vault.trusted_owner_sids(), owner), root, shallow=True,
                                               agent_sid=agent_sid, transient_children=True)
                    self.assertTrue(ok_report["ok"], ok_report)
                    fail_report = vault.boundary(scratch, (*vault.trusted_owner_sids(), owner), root, shallow=True,
                                                 agent_sid=agent_sid, transient_children=False)
                    self.assertFalse(fail_report["ok"])


if __name__ == "__main__":
    unittest.main()
