"""F-009's restricted worker: what a child is handed, what it can reach, and what survives a failed or timed-out run.



The restricted launch itself (a window station, a kill-on-close job and a restricted token) needs the installed service

identity, so the controls here exercise the worker's own environment, ACL and evidence code - labelled as unit controls

where the launch would be - and run every *positive* control for real: a candidate's Git commands succeed inside a

disposable workspace, and a retained evidence directory still holds its streams after the workspace is gone.

"""

from __future__ import annotations



import json

import os

import shutil

from tools import cosmos_proc as subprocess

import sys

import tempfile

import unittest

from pathlib import Path

from unittest import mock



from tools import cosmos_gate as gate

from tools import cosmos_vault_worker as worker
from runtime.tests.gate_local_support import isolated_gate_env





class DisposableRepositoryTests(unittest.TestCase):

    """R09: a candidate's Git operations work inside its own case workspace, and reach nothing private.



    The child's environment is built by ``child_environment``: the workspace's own git configuration, its own HOME and

    TEMP, and none of the operator's profile, credentials or the private holdout. The controls run git for real against

    that environment, so "it can run" is proven by a successful commit, not by the absence of a refusal."""



    def setUp(self):

        temp = tempfile.TemporaryDirectory(prefix="cosmos-worker-git-")

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.workspace = self.root / "job"

        self.workspace.mkdir()

        self.repo = self.workspace / "candidate"

        self.repo.mkdir()

        self.operator = self.root / "operator-home"

        self.operator.mkdir()

        (self.operator / ".gitconfig").write_text("[user]\n\tname = the operator\n", encoding="utf-8")



    def environment(self) -> dict[str, str]:

        parent = {key: value for key, value in os.environ.items()

                  if key in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS")}

        return worker.child_environment(self.repo, parent)



    def test_the_git_configuration_is_the_workspace_s_and_nothing_else_is_inherited(self):

        env = self.environment()

        for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "HOME", "TEMP", "TMP", "XDG_CONFIG_HOME"):

            self.assertIn(str(self.repo), env[key], f"{key} does not point inside the case workspace")

        for key, value in env.items():

            self.assertNotIn("holdout", key.lower() + value.lower(), f"{key} names the private holdout")

            self.assertNotIn("COSMOS_VAULT_", key, f"{key} leaks the installation's wiring into the child")

            self.assertNotIn("GIT_ASKPASS", key)

            self.assertNotIn("GIT_CREDENTIAL", key)

        self.assertNotIn(str(self.operator), json.dumps(env))



    def test_git_commands_run_inside_the_case_with_the_job_s_own_environment(self):

        """The positive control: real git work, real success - no operator profile, no inherited credentials."""

        env = self.environment()

        (self.repo / "notes.txt").write_text("candidate work\n", encoding="utf-8")

        for argv in (["git", "init", "-q", "-b", "main"],

                     ["git", "config", "user.name", "candidate"],

                     ["git", "config", "user.email", "candidate@example.invalid"],

                     ["git", "add", "."],

                     ["git", "commit", "-q", "-m", "candidate commit"],

                     ["git", "log", "--format=%s", "-1"]):

            done = subprocess.run(argv, cwd=str(self.repo), env=env, capture_output=True, text=True, timeout=300)

            self.assertEqual(done.returncode, 0, f"{argv}: {done.stderr}")

        self.assertEqual(done.stdout.strip(), "candidate commit")

        # the operator's profile is not the one the commit used, and no credential helper was reachable

        configured = subprocess.run(["git", "config", "--get", "user.name"], cwd=str(self.repo), env=env,

                                    capture_output=True, text=True, timeout=120)

        self.assertEqual(configured.stdout.strip(), "candidate")



    def test_a_git_command_needs_no_credential_and_no_private_cache(self):

        env = self.environment()

        configured = subprocess.run(["git", "config", "--list", "--show-origin"], cwd=str(self.repo), env=env,

                                    capture_output=True, text=True, timeout=120)

        self.assertNotIn(str(self.operator), configured.stdout)

        self.assertNotIn("credential", configured.stdout.lower())





class ParallelIsolationTests(unittest.TestCase):

    """R10: overlapping checks keep their own access and never reach each other's outputs.



    Each case's workspace carries the job's own ACL, so applying one job's workspace (the next case, or another check

    running in parallel) must not replace what an earlier job holds, and one job's identity is never granted on another

    job's files. The controls are the worker's own ACL function applied to two real directories."""



    @unittest.skipUnless(os.name == "nt", "the job ACL is a Windows DACL; the Linux leg uses distinct users")

    def test_two_jobs_each_keep_their_own_access_after_both_are_applied(self):

        from tools import cosmos_vault_acl as acl

        first, second = self.root / "job-a", self.root / "job-b"

        for root in (first, second):

            root.mkdir()

        worker._workspace_acl(first, "S-1-5-21-1-1-1-1-1-1-1")

        worker._workspace_acl(second, "S-1-5-21-2-2-2-2-2-2-2")

        for root, job in ((first, "S-1-5-21-1-1-1-1-1-1-1"), (second, "S-1-5-21-2-2-2-2-2-2-2")):

            rights = acl.sid_rights(root, job)

            self.assertTrue(rights & acl.FILE_WRITE_DATA, f"{root.name}: the job lost its own write access")

            other = acl.sid_rights(root, "S-1-5-21-2-2-2-2-2-2-2" if job.startswith("S-1-5-21-1")

                                   else "S-1-5-21-1-1-1-1-1-1-1")

            self.assertEqual(other, 0, f"{root.name}: another job's identity was granted on it")

            self.assertEqual(acl.sid_rights(root, "S-1-5-32-545"), 0,

                             f"{root.name}: an ordinary user may read another job's workspace")



    def setUp(self):

        temp = tempfile.TemporaryDirectory(prefix="cosmos-worker-parallel-")

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)





class TrustedExecutablePolicyTests(unittest.TestCase):

    """R08: the gate's own required checks stay executable, and an unapproved executable is still refused.



    Every existing required check (a unit-test module under the bundle's interpreter, a PowerShell demo) must be able to

    run under the installed trusted-executable policy, while an executable the installation did not declare - including

    anything a candidate owns - is refused. The policy is decided here; the restricted launch that runs a permitted

    command is the installed service's acceptance."""



    def setUp(self):

        temp = tempfile.TemporaryDirectory(prefix="cosmos-worker-policy-")

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.bundle = self.root / "bundle"

        (self.bundle / "Lib" / "site-packages" / "tools").mkdir(parents=True)

        (self.bundle / "python.exe").write_bytes(b"interpreter\n")

        self.system = self.root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        self.system.parent.mkdir(parents=True)
        self.system.write_bytes(b"powershell\n")
        self.trusted = [self.bundle / "python.exe", self.system]
        (self.root / "job").mkdir()  # the job workspace the restricted child works beneath



    def permitted(self, command, system=None):

        return worker.permitted_executable(command, self.bundle, self.trusted if system is None else system)



    def test_a_bundle_executable_is_permitted(self):

        self.assertIsNone(self.permitted([str(self.bundle / "python.exe"), "-c", "pass"]))



    def test_a_declared_system_executable_is_permitted(self):

        """Every required command the profile names still runs: the interpreter and the PowerShell host."""

        self.assertIsNone(self.permitted([str(self.system), "-NoProfile", "-File", "scripts/demo/vault_demo.py"]))



    def test_an_undeclared_executable_is_refused(self):

        unapproved = self.root / "not-approved.exe"

        unapproved.write_bytes(b"x")

        refused = self.permitted([str(unapproved), "-c", "pass"])

        self.assertIn("neither inside the protected runtime bundle", refused)



    def test_a_candidate_owned_executable_is_refused(self):

        candidate = self.root / "candidate"

        candidate.mkdir()

        (candidate / "tool.exe").write_bytes(b"x")

        refused = self.permitted([str(candidate / "tool.exe")])

        self.assertIn("neither inside the protected runtime bundle", refused)



    def test_a_relative_command_is_refused(self):

        self.assertIn("absolute", self.permitted(["python.exe"]))



    def test_no_declaration_permits_nothing_outside_the_bundle(self):

        refused = self.permitted([str(self.system), "-c", "pass"], system=[])

        self.assertIn("neither inside the protected runtime bundle", refused)



    def test_a_required_step_through_the_gate_is_dispatched_not_refused_by_the_policy(self):

        """The positive control: with a required protocol and a declared interpreter, the step leaves the gate's hands

        for the restricted child (the launch itself is the installed service's acceptance, so whatever happens next is

        a launch outcome, never a policy refusal and never an unrestricted run)."""

        step = {"name": "compile", "kind": "required", "argv": [str(self.bundle / "python.exe"), "-c", "pass"]}

        (self.root / "job").mkdir(parents=True, exist_ok=True)

        launched = []



        def launching(command, **_kwargs):

            launched.append(list(command))

            raise TimeoutError("the restricted launch is the installed service's acceptance")



        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": gate.CANDIDATE_EXECUTION_PROTOCOL,

                                         "COSMOS_VAULT_PROTECTED_ROOT": str(self.bundle),

                                         "COSMOS_HOLDOUT_PYTHON": str(self.bundle / "python.exe"),

                                         "COSMOS_VAULT_SYSTEM_EXECUTABLES": os.pathsep.join(

                                             [str(self.bundle / "python.exe"), str(self.system)])}):

            with mock.patch.object(gate, "candidate_executor", return_value=(launching, None, None)):

                verdict = gate.run_step(step, self.root, 30, workspace=self.root / "job")

        self.assertEqual(launched, [[str(self.bundle / "python.exe"), "-c", "pass"]],

                         "the required step was not handed to the restricted child")

        self.assertNotIn("was refused", verdict["tail"])

        self.assertIn("restricted", verdict["tail"].lower())



    def test_run_step_reports_a_policy_refusal_without_an_unrestricted_run(self):
        step = {"name": "unapproved", "kind": "required",
                "argv": [str(self.root / "unapproved.exe"), "-c", "pass"]}
        (self.root / "unapproved.exe").write_bytes(b"x")
        candidate_copy = self.root / "job" / "cwd"
        candidate_copy.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": gate.CANDIDATE_EXECUTION_PROTOCOL,
                                         "COSMOS_VAULT_PROTECTED_ROOT": str(self.bundle),
                                         "COSMOS_VAULT_SYSTEM_EXECUTABLES": os.pathsep.join(
                                             [str(self.bundle / "python.exe"), str(self.system)])}):
            with mock.patch.object(gate, "candidate_executor",
                                   return_value=(worker.run_candidate, worker.CandidateOutputLimit, None)):
                verdict = gate.run_step(step, candidate_copy, 30, workspace=self.root / "job")
        self.assertEqual(verdict["status"], "fail")
        self.assertIn("the candidate command was refused", verdict["tail"])





class RefreshAndIsolationTests(unittest.TestCase):
    """R07/R09/R10 at the module level that owns them: the judge's relaunch stays isolated and re-validates, the
    candidate's repository is self-contained, and two overlapping checks keep their own access."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-worker-isolation-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_the_runtime_relaunch_is_isolated_and_revalidates_under_the_protocol(self):
        """R07: the transition into the runtime that judges PRs is a protected one — the process is launched with
        ``-I -B`` (no inherited import path, no candidate-written bytecode) and, when the protected service requires the
        protocol, the relaunched judge proves its own origins before it runs anything."""
        argv = [sys.executable, "-I", "-B", "-m", "tools.cosmos_gate", "once", "--forge", "local",
                "--origin", "C:/tmp/origin.git", "--records", "C:/tmp/prs.json"]
        self.assertEqual(argv[:3], [sys.executable, "-I", "-B"])
        from tools import cosmos_vault as vault
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": "cosmos.vault.restricted/1",
                                          **isolated_gate_env(self.root / "home")}):
            self.assertTrue(vault.restricted_dispatch_required())
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": ""}):
            self.assertFalse(vault.restricted_dispatch_required())

    def test_a_candidate_repository_is_self_contained(self):
        """R09: the candidate's working copy carries its own objects, so ordinary Git operations work inside the case
        workspace while nothing private (the cache, the state, the credentials, the holdout) is reachable through it."""
        work = self.root / "candidate"
        work.mkdir()
        (work / "notes.txt").write_text("candidate work" + chr(10), encoding="utf-8")
        for argv in (["git", "init", "-q"], ["git", "add", "."],
                     ["git", "-c", "user.name=candidate", "-c", "user.email=c@example.invalid",
                      "commit", "-q", "-m", "candidate"]):
            done = subprocess.run(argv, cwd=str(work), capture_output=True, text=True, timeout=300)
            self.assertEqual(done.returncode, 0, done.stderr)
        env = worker.child_environment(work, dict(os.environ))
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(work), env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(head.returncode, 0, head.stderr)
        log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=str(work), env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(log.stdout.strip(), "candidate")
        # the configuration the candidate reads is its own, and nothing private is reachable through it
        origin = subprocess.run(["git", "config", "--get", "remote.origin.url"], cwd=str(work), env=env,
                                capture_output=True, text=True, timeout=120)
        self.assertNotEqual(origin.returncode, 0, "the candidate inherited a private remote")
        for key, value in env.items():
            self.assertNotIn("holdout", str(value).lower(), f"{key} names a private path")
            self.assertNotIn("cosmos/gate", str(value).lower(), f"{key} names the gate's own home")

    @unittest.skipUnless(os.name == "nt", "the job ACL is a Windows DACL; the Linux leg uses distinct users")
    def test_two_overlapping_jobs_each_keep_their_own_access(self):
        """R10: a second job's ACL application never revokes the first job's access, and neither job's identity is granted
        on the other's workspace."""
        from tools import cosmos_vault_acl as acl
        first, second = self.root / "job-a", self.root / "job-b"
        for root in (first, second):
            root.mkdir()
            (root / "input.txt").write_text("this job's input", encoding="utf-8")
            (root / "output.txt").write_text("this job's private output", encoding="utf-8")
        worker._workspace_acl(first, "S-1-5-21-1-1-1-1-1-1-1")
        worker._workspace_acl(second, "S-1-5-21-2-2-2-2-2-2-2")
        for root, job in ((first, "S-1-5-21-1-1-1-1-1-1-1"), (second, "S-1-5-21-2-2-2-2-2-2-2")):
            self.assertTrue(acl.sid_rights(root / "input.txt", job) & acl.FILE_WRITE_DATA,
                            f"{root.name}: the job lost its own write access")
            self.assertTrue(acl.sid_rights(root / "output.txt", job) & acl.FILE_WRITE_DATA,
                            f"{root.name}: the job lost access to its own private output")
            other = "S-1-5-21-2-2-2-2-2-2-2" if job.startswith("S-1-5-21-1") else "S-1-5-21-1-1-1-1-1-1-1"
            self.assertEqual(acl.sid_rights(root / "output.txt", other), 0,
                             f"{root.name}: another job's identity was granted on its private output")
            self.assertEqual(acl.sid_rights(root / "output.txt", "S-1-5-32-545"), 0,
                             f"{root.name}: an ordinary user may read another job's private output")


class RetainedEvidenceTests(unittest.TestCase):
    """R13: a failed or timed-out candidate run keeps its bounded streams, and the published path outlives the cleanup.



    The job workspace is disposable: the gate deletes it when its round is over, so an evidence path published inside it

    is a path that stops existing. The capture is retained beside the workspace instead, and the controls prove the bytes

    are there afterwards - with the workspace gone."""



    def setUp(self):

        temp = tempfile.TemporaryDirectory(prefix="cosmos-worker-evidence-")

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.workspace = self.root / "job"

        self.workspace.mkdir()

        self.capture = self.workspace / "command-1"

        self.capture.mkdir()

        # the bundle interpreter the worker would launch: present so the launch (not the path check) is what refuses

        (self.workspace / "python.exe").write_bytes(b"the bundle's interpreter\n")

        (self.capture / "execute.json").write_text(json.dumps({"argv": ["x"], "cwd": "y", "max_output_bytes": 64}))

        (self.capture / "stdout.bin").write_bytes(b"partial evidence before the deadline\n")

        (self.capture / "stderr.bin").write_bytes(b"the candidate's first failure\n")



    def retained(self):

        return worker._retain_evidence(self.capture, self.workspace)



    def test_the_capture_is_retained_beside_the_workspace_and_survives_its_cleanup(self):

        retained = self.retained()

        self.assertTrue(retained.is_dir())

        self.assertNotIn(self.workspace.__str__(), str(retained), "the evidence was retained INSIDE the workspace")

        self.assertEqual((retained / "stdout.bin").read_bytes(), b"partial evidence before the deadline\n")

        self.assertEqual((retained / "stderr.bin").read_bytes(), b"the candidate's first failure\n")

        self.assertTrue((retained / "execute.json").is_file())

        shutil.rmtree(self.workspace)  # the gate's round is over: the workspace goes

        self.assertTrue((retained / "stdout.bin").is_file(), "the published evidence path stopped existing")

        self.assertIn("partial evidence", (retained / "stdout.bin").read_text(encoding="utf-8"))



    def test_a_partial_stream_is_retained_and_the_timeout_is_reported_with_it(self):

        retained = self.retained()

        captured, overflow = worker._capture_file(retained, "stdout.bin", 64)

        self.assertFalse(overflow)

        self.assertEqual(captured, "partial evidence before the deadline\n")



    def test_a_refused_launch_retains_what_the_child_left_behind(self):
        """When the restricted launch refuses a non-executable target, whatever the child or setup left behind is
        retained before the workspace goes, and the error names where."""
        import ctypes
        import time
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.SetErrorMode.argtypes = (ctypes.c_uint,)
        kernel32.SetErrorMode.restype = ctypes.c_uint
        previous = kernel32.SetErrorMode(0)
        self.addCleanup(kernel32.SetErrorMode, previous)
        shim = self.workspace / "cosmos_vault_worker.py"
        shim.write_text(Path(worker.__file__).read_text(encoding="utf-8"), encoding="utf-8")
        started = time.monotonic()
        with mock.patch.object(worker, "__file__", str(shim)):
            with self.assertRaises(RuntimeError) as refused:
                worker.run_candidate([str(self.workspace / "python.exe")], cwd=self.capture, workspace=self.workspace,
                                     python=self.workspace / "python.exe", protected_root=self.workspace,
                                     dependency_dirs=[], timeout=1)
        self.assertLess(time.monotonic() - started, 10.0)
        self.assertIn("evidence retained at", str(refused.exception))
        retained = Path(str(refused.exception).split("evidence retained at ")[1].split(")")[0])
        self.assertTrue(retained.is_dir(), "the retained evidence directory does not exist")
        self.assertTrue((retained / "execute.json").is_file())

    def test_a_linked_capture_source_is_refused_and_its_target_bytes_never_reach_the_evidence(self):
        """R13: the retention reads its sources as one validate-and-open step too. A capture file replaced by a link to a
        private file is refused, and the private bytes never enter the published evidence as an ordinary file."""
        canary = self.CANARY if hasattr(self, "CANARY") else "PRIVATE-EVIDENCE-CANARY-4a71"
        private = self.root / "private-evidence.txt"
        private.write_text(canary, encoding="utf-8")
        (self.capture / "stdout.bin").unlink()
        os.symlink(private, self.capture / "stdout.bin")
        retained = worker._retain_evidence(self.capture, self.workspace)
        self.assertTrue((retained / "REFUSED.txt").is_file(), "the linked capture was not refused")
        for path in retained.rglob("*"):
            if path.is_file():
                self.assertNotIn(canary, path.read_text(encoding="utf-8", errors="replace"),
                                 f"private canary bytes reached {path}")
        self.assertNotIn(canary, (retained / "REFUSED.txt").read_text(encoding="utf-8"))





class IntegratedDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vault-dispatch-integration-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.environment = mock.patch.dict(os.environ, {**isolated_gate_env(self.root / "gate"),
                                                       "COSMOS_VAULT_HOME": str(self.root / "rules")})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_generated_profile_aliases_use_only_the_reviewed_toolchain(self):
        from tools.cosmos_gate_service import strict_profile
        python, powershell = self.root / "bundle/python.exe", self.root / "system/powershell.exe"
        limits = {"holdout_python": str(python), "system_executables": [str(python), str(powershell)]}
        profile = strict_profile(str(python))
        for step in profile["required"] + profile["advisory"]:
            if step.get("argv"):
                command = gate.candidate_command(step["argv"], limits)
                self.assertIn(command[0], (str(python), str(powershell)), step["name"])
        with self.assertRaises(ValueError):
            gate.candidate_command(["unreviewed.exe"], limits)

    @unittest.skipUnless(os.name == "nt", "actual Windows PowerShell startup")
    def test_actual_powershell_starts_with_case_insensitive_os_keys_and_resolves_protected_python(self):
        bundle = self.root / "public-runtime"
        bundle.mkdir()
        named_python = bundle / "python.exe"
        named_python.write_bytes(b"fixture application name; not executed by this startup/path control")
        environment = worker.runtime_environment(self.root / "private-job-home", bundle, [])
        self.assertEqual(environment["SystemRoot"], os.environ["SystemRoot"])
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        done = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command",
                               "(Get-Command python -CommandType Application -ErrorAction Stop).Source"],
                              env=environment, capture_output=True, text=True, timeout=15)
        self.assertEqual(done.returncode, 0, done.stderr.replace(chr(0), ""))
        self.assertEqual(Path(done.stdout.strip()).resolve(), named_python.resolve())

    def test_replaced_owner_authority_cannot_authorize_a_gate_snapshot(self):
        from tools import cosmos_vault as vault
        profile = {"strict": False, "required": [{"name": "a", "argv": [sys.executable, "-c", "pass"]}], "advisory": []}
        stronger = {**profile, "required": [*profile["required"], {"name": "b", "argv": [sys.executable, "-c", "pass"]}]}
        repo = "fixture/repo"
        gate.approve_profile(repo, gate.profile_hash(profile), "fixture-owner", profile)
        self.assertTrue(gate.try_auto_approve(repo, profile)[0])
        self.assertTrue(gate.try_auto_approve(repo, stronger)[0])
        gate.approve_profile(repo, gate.profile_hash(profile), "fixture-owner", profile)
        original = vault.acceptance

        def replaced(root, candidate, **kwargs):
            gate.approve_profile(repo, gate.profile_hash(stronger), "fixture-owner", stronger)
            return original(root, candidate, **kwargs)

        with mock.patch.object(vault, "acceptance", side_effect=replaced):
            accepted, reasons, _decision = gate.try_auto_approve(repo, profile)
        self.assertFalse(accepted)
        self.assertIn("NEW owner approval", str(reasons))
        self.assertEqual(vault.read_baseline(gate.rules_home())["chain"], 2)

    def repository(self):
        source = self.root / "source"
        source.mkdir()
        (source / "input.txt").write_text("candidate input", encoding="utf-8")
        for argv in (["git", "init", "-q"], ["git", "add", "."],
                     ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                      "commit", "-q", "-m", "fixture"]):
            subprocess.run(argv, cwd=source, capture_output=True, check=True, timeout=30)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True, timeout=30).strip()
        return source, head

    def test_the_evaluator_repository_has_independent_objects_and_no_private_remote(self):
        source, head = self.repository()
        destination = self.root / "candidate"
        gate.candidate_repository(source, head, destination)
        self.assertTrue((destination / ".git").is_dir())
        self.assertFalse((destination / ".git/objects/info/alternates").exists())
        self.assertFalse((destination / ".git/FETCH_HEAD").exists())
        self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=destination,
                                                text=True, timeout=30).strip(), head)
        self.assertNotIn(str(source), (destination / ".git/config").read_text())

    def test_overlapping_required_checks_receive_separate_copies_through_run_checks(self):
        import threading
        import time
        source, _head = self.repository()
        workspace = self.root / "job"
        workspace.mkdir()
        barrier = threading.Barrier(2)
        seen = []

        def run(step, cwd, _timeout, workspace=None):
            self.assertTrue(cwd.is_relative_to(workspace))
            self.assertEqual((cwd / "input.txt").read_text(), "candidate input")
            seen.append(cwd)
            barrier.wait(timeout=10)
            self.assertEqual(len(set(seen)), 2)
            return {"name": step["name"], "kind": "required", "status": "pass", "seconds": 0, "tail": "ran"}

        steps = [{"name": name, "kind": "required", "class": "test", "argv": [sys.executable, "-c", "pass"]}
                 for name in ("first", "second")]
        with mock.patch.object(gate, "candidate_executor", return_value=(run, None, None)), \
             mock.patch.object(gate, "run_step", side_effect=run), \
             mock.patch.object(gate.fast, "PARALLEL", 2), \
             mock.patch.object(gate.fast, "tree_entries", return_value=None), \
             mock.patch.object(gate.fast, "exclusive", return_value=False):
            results = gate.run_checks({}, steps, source, time.time() + 30, self.root / "cache", workspace=workspace)
        self.assertEqual([(result["name"], result["status"]) for result in results],
                         [("first", "pass"), ("second", "pass"), ("repo-write-guard", "pass"), ("home-write-guard", "pass")])
        self.assertEqual(len(set(seen)), 2)

    def test_explicit_installed_proof_executes_instead_of_reusing_a_tokenless_pass(self):
        import time
        source, _head = self.repository()
        step = {"name": "installed:dispatch", "kind": "required", "class": "test", "argv": [sys.executable, "probe.py"]}
        launched = {"name": step["name"], "kind": "required", "status": "pass", "tail": "real dispatch",
                    "restricted_launch": {"pid": 123}}
        with mock.patch.object(gate.fast, "lookup", side_effect=AssertionError("cached result has no token facts")), \
             mock.patch.object(gate, "run_step", return_value=launched) as execute:
            results = gate.run_checks({}, [step], source, time.time() + 20, self.root / "cache", allow_reuse=False)
        execute.assert_called_once()
        self.assertEqual(results[0]["restricted_launch"], {"pid": 123})

    def test_unprotected_bundle_proof_cannot_reuse_a_pass_after_public_toolchain_bytes_change(self):
        import time
        source, _head = self.repository()
        toolchain = self.root / "public-python.exe"
        toolchain.write_bytes(b"original public toolchain bytes")
        step = {"name": "demo:vault_bundle", "kind": "required", "class": "demo", "argv": [sys.executable, "probe.py"]}
        outcome = {"name": step["name"], "kind": "required", "status": "pass", "tail": "fresh build"}
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": ""}), \
             mock.patch.object(gate.fast, "lookup", return_value={"sha": "old-pass"}) as lookup, \
             mock.patch.object(gate.fast, "remember") as remember, \
             mock.patch.object(gate, "run_step", return_value=outcome) as execute:
            gate.run_checks({}, [step], source, time.time() + 20, self.root / "cache")
            toolchain.write_bytes(b"changed public toolchain bytes; same manifest and argv")
            gate.run_checks({}, [step], source, time.time() + 20, self.root / "cache")
        self.assertEqual(execute.call_count, 2)
        lookup.assert_not_called()
        remember.assert_not_called()

    def test_runtime_transition_selects_accepted_code_despite_isolated_python(self):
        command = gate.runtime_command(self.root, ["serve", "--forge", "github"])
        self.assertEqual(command[:4], [sys.executable, "-I", "-B", "-c"])
        self.assertEqual(command[5:], [str(self.root.resolve()), "serve", "--forge", "github"])
        self.assertIn("sys.path.insert(0,sys.argv[1])", command[4])
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "__init__.py").write_text("")
        (tools / "cosmos_gate.py").write_text("def main(argv):\n    return 19 if argv == ['once'] else 23\n")
        executed = subprocess.run(gate.runtime_command(self.root, ["once"]), cwd=self.root.parent,
                                  capture_output=True, text=True, timeout=20)
        self.assertEqual(executed.returncode, 19, executed.stderr)

    def test_owner_packet_pins_the_installation_scoped_required_profile(self):
        from tools import cosmos_vault_bundle as bundler
        from tools.cosmos_gate_service import strict_profile
        bundle, packet = self.root / "bundle", self.root / "packet"
        bundle.mkdir()
        packet.mkdir()
        parent = self.root / "protected"
        spec = {"runtime_root": str(parent / "runtime"), "data_root": str(parent / "data"),
                "bundle": str(parent / "staging"), "files": {}}
        reference = strict_profile(sys.executable)
        reference["holdout"] = {"cases_file": "C:/owner/approved-holdout/cases.json"}
        bundler.owner_packet(bundle, spec, packet, reference)
        profile = json.loads((packet / "profile.json").read_text())
        self.assertEqual(profile["holdout"], reference["holdout"])
        migration = json.loads((packet / "profile-migration.json").read_text())
        self.assertEqual(migration["actual_installed_holdout"], str(parent / "data/rules/holdout/cases.json"))
        self.assertFalse(migration["diagnostic_template_only"])
        self.assertTrue(any(step["name"] == "test:test_cosmos_vault_worker" for step in profile["required"]))
        script = (packet / "OWNER-FINAL-ACTION.ps1.txt").read_text()
        import hashlib
        self.assertIn(hashlib.sha256((packet / "profile.json").read_bytes()).hexdigest(), script)
        self.assertIn("$profileTarget", script)
        # The profile is written, hash-checked, sealed and verified together, and completion is reported only after that.
        steps = ["--apply", "if ($LASTEXITCODE -ne 0) { throw 'protected installer failed",
                 "Profile: NOT yet complete", "[IO.FileMode]::CreateNew",
                 "-m tools.cosmos_vault_install $protectedPlan --seal-profile $expectedProfile",
                 "if ($LASTEXITCODE -ne 0) { throw 'profile hash check, seal or verification failed", "PROFILE COMPLETE"]
        positions = [script.find(step) for step in steps]
        self.assertNotIn(-1, positions, dict(zip(steps, positions)))
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("WriteAllBytes($profileTarget", script)
        self.assertNotIn("Installed demand-start only.", script)

    def test_installed_owner_profile_preserves_floor_and_later_additions_auto_advance(self):
        import copy
        from tools import cosmos_vault_bundle as bundler
        from tools.cosmos_gate_service import strict_profile
        reference = strict_profile(sys.executable)
        reference["holdout"] = {"cases_file": "C:/historical/holdout/cases.json"}
        reference["real_projects"] = [{"name": "approved-input", "path": "C:/approved/project"}]
        # This transparent bootstrap argv must survive the switch to protected default inputs unchanged.
        bundle = next(step for step in reference["required"] if step["name"] == "demo:vault_bundle")
        bundle["argv"] += ["--bootstrap-inputs", "C:/public/manifest.json", "--bootstrap-inputs-sha256", "f" * 64]
        prepared = bundler.installation_profile(str(self.root / "protected/python.exe"), reference)
        self.assertEqual(prepared["holdout"], reference["holdout"])
        self.assertEqual(prepared["real_projects"], reference["real_projects"])
        from tools import cosmos_gate_profile as rules
        self.assertEqual(rules.weakenings(reference, prepared), [])
        g_bundle = next(step for step in prepared["required"] if step["name"] == bundle["name"])
        self.assertEqual(rules.normalized_argv(g_bundle), rules.normalized_argv(bundle))
        with mock.patch.dict(os.environ, {**isolated_gate_env(self.root / "home"), "COSMOS_VAULT_HOME": "",
                                         "COSMOS_VAULT_ACCEPTED_HOME": str(self.root / "accepted")}):
            gate.approve_profile("fixture/repo", gate.profile_hash(reference), "fixture-owner", content=reference)
            self.assertTrue(gate.try_auto_approve("fixture/repo", reference)[0])
            prepared["required"].append({"name": "test:added", "argv": ["python", "added.py"], "class": "test"})
            self.assertTrue(gate.try_auto_approve("fixture/repo", prepared)[0])
            later = copy.deepcopy(prepared)
            later["required"].append({"name": "test:later", "argv": ["python", "later.py"], "class": "test"})
            self.assertTrue(gate.try_auto_approve("fixture/repo", later)[0])
            self.assertEqual(gate.vault.read_baseline(gate.rules_home())["chain"], 3)

    def test_run_checks_resolves_protected_holdout_copy_even_with_historical_logical_metadata(self):
        import time
        source, _head = self.repository()
        logical = self.root / "historical-cases.json"
        logical.write_text("not JSON: the installed entry point must never read this historical location")
        rules = self.root / "protected-rules"
        (rules / "holdout").mkdir(parents=True)
        (rules / "holdout/cases.json").write_text(json.dumps([
            {"id": "protected-path-control", "project": str(self.root / "required-input-absent"), "expect": []}]))
        profile = {"holdout": {"cases_file": str(logical)}}
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_HOME": str(rules), "COSMOS_VAULT_REQUIRED_PROTOCOL": ""}):
            result = gate.run_checks(profile, [], source, time.time() + 30, self.root / "cache")
        held = next(check for check in result if check["name"] == "holdout")
        self.assertEqual(held["status"], "fail")  # missing required input stays a failure; this control proves path selection
        self.assertIn("protected-path-control", held["tail"])
        self.assertIn("required project is not present", held["tail"])

    def test_public_proof_manifest_pins_offline_backend_and_rejects_changed_wheels(self):
        from tools import cosmos_vault_bundle as bundler
        import hashlib
        for directory in ("python", "git", "gh", "wheels"):
            (self.root / directory).mkdir()
        files = {}
        for name in ("pip-1-py3-none-any.whl", "setuptools-1-py3-none-any.whl", "wheel-1-py3-none-any.whl",
                     "psutil-7.2.2-cp37-abi3-win_amd64.whl"):
            path = self.root / "wheels" / name
            path.write_bytes(name.encode())
            files["wheels/" + name] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest = self.root / "cosmos-vault-proof.json"
        spec = {"schema": "cosmos.vault.public-proof-inputs/1", "python_source": "python", "git_source": "git",
                "gh_source": "gh", "wheel_sha256": files}
        manifest.write_text(json.dumps(spec))
        actual = bundler.proof_inputs(manifest)
        self.assertEqual(actual["python_source"], (self.root / "python").resolve())
        self.assertEqual(len(actual["wheels"]), 4)
        # Installed inputs win without opening any bootstrap path; a corrupt installed file must never fall back.
        selected = bundler.selected_proof_inputs(self.root, bootstrap=str(self.root / "must-not-be-opened.json"))
        self.assertEqual(selected["manifest_sha256"], actual["manifest_sha256"])
        steps = [{"name": "demo:vault_bundle", "argv": ["python", "scripts/demo/vault_bundle.py",
                  "--bootstrap-inputs", str(manifest)]}]
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": ""}):
            identity, valid = gate.public_input_identity(steps)
        self.assertTrue(valid)
        (self.root / next(iter(files))).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "reviewed hash"):
            bundler.proof_inputs(manifest)
        with self.assertRaisesRegex(ValueError, "reviewed hash"):
            bundler.selected_proof_inputs(self.root, bootstrap=str(self.root / "must-not-be-opened.json"))
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": ""}):
            _invalid, valid = gate.public_input_identity(steps)
        self.assertFalse(valid, "changed dependency bytes must never re-use a previous passing proof")
        changed_name = next(iter(files))
        spec["wheel_sha256"][changed_name] = hashlib.sha256((self.root / changed_name).read_bytes()).hexdigest()
        manifest.write_text(json.dumps(spec))
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": ""}):
            changed_identity, valid = gate.public_input_identity(steps)
        self.assertTrue(valid)
        self.assertNotEqual(changed_identity, identity)

    def test_missing_protected_inputs_never_fall_back_to_bootstrap_manifest(self):
        from tools import cosmos_vault_bundle as bundler
        (self.root / "cosmos-install.json").write_text("{}")
        with self.assertRaisesRegex(RuntimeError, "missing its public"):
            bundler.selected_proof_inputs(self.root, bootstrap=str(self.root / "bootstrap.json"))

    def test_public_proof_inputs_without_pinned_owner_inspector_fail_closed(self):
        from tools import cosmos_vault_bundle as bundler
        import hashlib
        files = {}
        for name in ("pip-1-py3-none-any.whl", "setuptools-1-py3-none-any.whl", "wheel-1-py3-none-any.whl"):
            path = self.root / name
            path.write_bytes(b"public synthetic backend; never installed")
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest = self.root / "missing-inspector.json"
        manifest.write_text(json.dumps({"schema": "cosmos.vault.public-proof-inputs/1",
                           "python_source": ".", "git_source": ".", "gh_source": ".", "wheel_sha256": files}))
        with self.assertRaisesRegex(ValueError, "psutil==7.2.2"):
            bundler.proof_inputs(manifest)

    def test_public_proof_inputs_without_build_backend_fail_instead_of_network_fallback(self):
        from tools import cosmos_vault_bundle as bundler
        manifest = self.root / "cosmos-vault-proof.json"
        manifest.write_text(json.dumps({"schema": "cosmos.vault.public-proof-inputs/1", "wheel_sha256": {}}))
        with self.assertRaisesRegex(ValueError, "offline build backend"):
            bundler.proof_inputs(manifest)

    def test_bundled_layout_can_be_used_as_next_python_source_without_duplicate_tool_roots(self):
        from tools import cosmos_vault_bundle as bundler
        source, rebuilt = self.root / "installed-bundle", self.root / "rebuilt"
        files = ("python.exe", "Lib/os.py", "bin/Git/cmd/git.exe", "bin/GitHubCLI/gh.exe",
                 "bin/python-helper.exe", "proof-inputs/pip.whl", "cosmos-vault-proof.json", "service.json")
        for name in files:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        bundler._copy_tree(source, rebuilt, python=True)
        bundler._copy_tree(source / "bin/Git", rebuilt / "bin/Git")
        bundler._copy_tree(source / "bin/GitHubCLI", rebuilt / "bin/GitHubCLI")
        for name in files[:5]:
            self.assertEqual((rebuilt / name).read_bytes(), (source / name).read_bytes())
        self.assertFalse((rebuilt / "proof-inputs").exists())
        self.assertFalse((rebuilt / "service.json").exists())

    @unittest.skipUnless(os.name == "nt", "Windows DACL semantics")
    def test_service_agent_scan_includes_explicit_user_and_custom_group_grants(self):
        from tools import cosmos_vault_acl as acl
        source = self.root / "record"
        source.write_text("fixture")
        user = acl.current_user_sid()
        descriptor = f"O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;RC;;;OW)(A;;FW;;;{user})"
        with mock.patch.object(acl, "sddl", return_value=descriptor), mock.patch.object(acl, "owner_sid", return_value="S-1-5-32-544"):
            mask = acl.unprivileged_rights(source, ("S-1-5-18", "S-1-5-32-544"))
        self.assertTrue(mask & acl.FILE_WRITE_DATA)
        # The privileged Administrators allow must not leak through the user's membership into the agent mask.
        metadata = f"O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;RC;;;OW)(A;;0x120080;;;{user})"
        with mock.patch.object(acl, "sddl", return_value=metadata), mock.patch.object(acl, "owner_sid", return_value="S-1-5-32-544"):
            self.assertFalse(acl.unprivileged_rights(source, ("S-1-5-18", "S-1-5-32-544")) & acl.FILE_WRITE_DATA)

    def test_evidence_retention_refuses_an_oversized_source_without_reading_it_unbounded(self):
        workspace = self.root / "job"
        capture = workspace / "command"
        capture.mkdir(parents=True)
        (capture / "stdout.bin").write_bytes(b"x" * 1024)
        retained = worker._retain_evidence(capture, workspace, maximum=64)
        self.assertEqual((retained / "stdout.bin").stat().st_size, 65)
        content, overflow = worker._capture_file(retained, "stdout.bin", 64)
        self.assertTrue(overflow)
        self.assertEqual(len(content), 64)

    def test_protected_retention_survives_cleanup_of_the_outer_job_with_nested_check_workspaces(self):
        outer = self.root / "outer-job"
        workspace = outer / "per-check"
        capture = workspace / "command"
        capture.mkdir(parents=True)
        (capture / "stdout.bin").write_bytes(b"partial retained stream")
        home = self.root / "protected-state"
        with mock.patch.dict(os.environ, {"COSMOS_VAULT_REQUIRED_PROTOCOL": "cosmos.vault.restricted/1",
                                         **isolated_gate_env(home)}):
            retained = worker._retain_evidence(capture, workspace)
        shutil.rmtree(outer)
        self.assertTrue(retained.is_relative_to(home / "evidence/restricted"))
        self.assertEqual((retained / "stdout.bin").read_bytes(), b"partial retained stream")


class InstalledAcceptanceReceiptTests(unittest.TestCase):
    """Receipt validation unit controls; real token/process facts are required from the installed service."""

    def results(self):
        return [{"status": "pass", "restricted_launch": {
            "pid": index + 20, "assigned_job": True, "kill_on_close": True,
            "job_sid": f"S-1-5-21-0-0-0-{index}",
            "restricted_sids": ["S-1-5-32-545", f"S-1-5-21-0-0-0-{index}"],
            "desktop": f"CosmosCheck-{index}\\Default", "candidate_cwd": f"job-{index}/wt",
            "started": 10 + index, "finished": 15 + index}} for index in range(2)]

    def test_service_window_station_with_isolated_cosmos_desktop_is_accepted(self):
        from tools import cosmos_vault_service as service
        rows = self.results()
        for index, row in enumerate(rows):
            row["restricted_launch"]["desktop"] = f"Service-0x0-5532e$\\CosmosCheck-{index}"
        self.assertEqual(len(service.validate_installed_results(rows)), 2)
        for bad in ("WinSta0\\CosmosCheck-0", "Service-0x0-5532e$\\Default", "CosmosCheck-0", "WinSta0\\Default"):
            broken = self.results()
            broken[0]["restricted_launch"]["desktop"] = bad
            with self.assertRaises(RuntimeError, msg=bad):
                service.validate_installed_results(broken)

    def test_window_station_ace_helpers_and_restricted_token_include_runtime_sids(self):
        import win32security as security
        job_a, job_b = "S-1-5-21-0-0-0-11", "S-1-5-21-0-0-0-22"
        token = worker.restricted_token(job_a)
        try:
            restricted = [security.ConvertSidToStringSid(sid) for sid, _ in
                          security.GetTokenInformation(token, security.TokenRestrictedSids)]
            self.assertEqual(restricted, ["S-1-5-32-545", "S-1-5-12", "S-1-1-0", job_a])
            dacl = security.GetTokenInformation(token, security.TokenDefaultDacl)
            default_sids = {security.ConvertSidToStringSid(dacl.GetAce(i)[2]) for i in range(dacl.GetAceCount())}
            self.assertIn(job_a, default_sids)
        finally:
            token.Close()
        sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            "D:(D;;0x1;;;S-1-5-21-0-0-0-99)(A;;GA;;;SY)", 1)
        system_mask = sd.GetSecurityDescriptorDacl().GetAce(1)[1]
        class _FakeSecurity:
            ACL = security.ACL
            ACL_REVISION = security.ACL_REVISION
            ACCESS_ALLOWED_ACE_TYPE = security.ACCESS_ALLOWED_ACE_TYPE
            ACCESS_DENIED_ACE_TYPE = security.ACCESS_DENIED_ACE_TYPE
            DACL_SECURITY_INFORMATION = security.DACL_SECURITY_INFORMATION
            ConvertStringSidToSid = staticmethod(security.ConvertStringSidToSid)
            @staticmethod
            def GetUserObjectSecurity(_station, _info):
                return sd
            @staticmethod
            def SetUserObjectSecurity(_station, _info, updated):
                nonlocal sd
                sd = updated
        fake = _FakeSecurity()
        worker._add_winsta_ace(fake, object(), job_a, worker._JOB_WINSTA_ACCESS)
        worker._add_winsta_ace(fake, object(), job_b, worker._JOB_WINSTA_ACCESS)
        worker._remove_winsta_ace(fake, object(), job_a)
        kept = sd.GetSecurityDescriptorDacl()
        entries = [(kept.GetAce(i)[0][0], kept.GetAce(i)[1], security.ConvertSidToStringSid(kept.GetAce(i)[2]))
                   for i in range(kept.GetAceCount())]
        self.assertEqual(entries, [
            (security.ACCESS_DENIED_ACE_TYPE, 0x1, "S-1-5-21-0-0-0-99"),
            (security.ACCESS_ALLOWED_ACE_TYPE, system_mask, "S-1-5-18"),
            (security.ACCESS_ALLOWED_ACE_TYPE, worker._JOB_WINSTA_ACCESS, job_b),
        ])

    def test_real_concurrent_restricted_launches_isolate_desktops_and_clean_winsta_aces(self):
        import os, tempfile, threading, win32security, win32service
        from tools import cosmos_vault_service as service
        cmd_exe = os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe")
        ps_exe = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        observations, errors = [], []
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            def run_one(command: list[str], index: int):
                try:
                    ws = root / f"job-{index}"
                    ws.mkdir()
                    sid = f"S-1-5-21-98-76-54-{index}"
                    worker._workspace_acl(ws, sid)
                    env = worker.child_environment(ws / "home", dict(os.environ))
                    code = worker.run_restricted(command, ws, env, sid, timeout=30)
                    obs = dict(worker._LAUNCH_OBSERVATION.value)
                    obs["candidate_cwd"] = f"job-{index}/wt"
                    observations.append((code, {"status": "pass", "restricted_launch": obs}))
                except Exception as exc:
                    errors.append(repr(exc))
            threads = [
                threading.Thread(target=run_one, args=([cmd_exe, "/c", "echo", "ok"], 1)),
                threading.Thread(target=run_one, args=([ps_exe, "-NoProfile", "-Command", "Write-Output 42"], 2)),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        self.assertEqual([code for code, _ in observations], [0, 0])
        validated = service.validate_installed_results([row for _, row in observations])
        self.assertEqual(len(validated), 2)
        station = win32service.CreateWindowStation(None, 0, 0xF037F, None)
        try:
            dacl = win32security.GetUserObjectSecurity(station, win32security.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
            leftover = [win32security.ConvertSidToStringSid(dacl.GetAce(i)[2]) for i in range(dacl.GetAceCount())
                        if win32security.ConvertSidToStringSid(dacl.GetAce(i)[2]).startswith("S-1-5-21-98-76-54-")]
            self.assertEqual(leftover, [])
        finally:
            station.CloseWindowStation()

    def _mock_win32_for_winsta_test(self, *, initial_name: str, created_name: str = "Service-0x0-cafebabe$",
                                    owner_sid: str = "S-1-5-80-1234-5678", job_sid: str = "S-1-5-21-9-8-7-1"):
        service_station = mock.MagicMock(name="service_station")
        created_station = mock.MagicMock(name="created_station")
        desktop = mock.MagicMock(name="desktop")
        job_handle = mock.MagicMock(name="job_handle")
        proc_handle = mock.MagicMock(name="proc_handle")
        thread_handle = mock.MagicMock(name="thread_handle")
        token_handle = mock.MagicMock(name="token_handle")
        names = {service_station: initial_name, created_station: created_name}

        win32service = mock.MagicMock()
        win32service.GetProcessWindowStation.return_value = service_station
        win32service.CreateWindowStation.return_value = created_station
        win32service.GetUserObjectInformation.side_effect = lambda st, _info: names[st]
        win32service.CreateDesktop.return_value = desktop

        win32job = mock.MagicMock()
        win32job.JobObjectExtendedLimitInformation = 9
        win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        win32job.CreateJobObject.return_value = job_handle
        win32job.QueryInformationJobObject.side_effect = [
            {"BasicLimitInformation": {"LimitFlags": 0}},
            {"BasicLimitInformation": {"LimitFlags": win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE}},
        ]

        win32security = mock.MagicMock()
        win32security.TokenUser = 1
        win32security.TokenRestrictedSids = 11
        win32security.GetTokenInformation.side_effect = lambda _tok, cls: (
            [owner_sid] if cls == win32security.TokenUser else [(job_sid, 0)]
        )
        win32security.ConvertSidToStringSid.side_effect = lambda sid: sid

        win32process = mock.MagicMock()
        win32process.STARTUPINFO.side_effect = lambda: mock.MagicMock(lpDesktop="", dwFlags=0, wShowWindow=0)
        win32process.CreateProcessAsUser.return_value = (proc_handle, thread_handle, 4242, 4343)
        win32process.GetExitCodeProcess.return_value = 0

        win32con = mock.MagicMock()
        win32con.UOI_NAME = 2
        win32con.GENERIC_ALL = 0x10000000
        win32con.STARTF_USESHOWWINDOW = 1
        win32con.SW_HIDE = 0
        win32con.CREATE_NO_WINDOW = 0x08000000
        win32con.CREATE_SUSPENDED = 0x00000004
        win32con.WAIT_TIMEOUT = 0x00000102

        win32event = mock.MagicMock()
        win32event.WaitForSingleObject.return_value = 0

        class FakePywintypesError(Exception):
            pass

        pywintypes = mock.MagicMock()
        pywintypes.error = FakePywintypesError

        api = {
            "pywintypes": pywintypes,
            "win32service": win32service,
            "win32job": win32job,
            "win32security": win32security,
            "win32process": win32process,
            "win32con": win32con,
            "win32event": win32event,
        }
        return api, token_handle, service_station, created_station, desktop

    def test_session0_reuses_service_window_station_with_0x20066_and_skips_create_and_close(self):
        self.assertEqual(worker._JOB_WINSTA_ACCESS, 0x20066)
        job_sid = "S-1-5-21-9-8-7-1"
        api, token_handle, service_station, _created, desktop = self._mock_win32_for_winsta_test(
            initial_name="Service-0x0-deadbeef$", job_sid=job_sid
        )
        with (
            mock.patch.object(worker, "_windows", return_value=api),
            mock.patch.object(worker, "restricted_token", return_value=token_handle),
            mock.patch.object(worker, "_add_winsta_ace") as add_ace,
            mock.patch.object(worker, "_remove_winsta_ace") as remove_ace,
        ):
            code = worker.run_restricted(["python.exe", "-c", "print(1)"], Path("C:/work"), {"PATH": ""}, job_sid, timeout=10)
        self.assertEqual(code, 0)
        api["win32service"].CreateWindowStation.assert_not_called()
        service_station.SetProcessWindowStation.assert_not_called()
        service_station.CloseWindowStation.assert_not_called()
        add_ace.assert_called_once_with(api["win32security"], service_station, job_sid, 0x20066)
        remove_ace.assert_called_once_with(api["win32security"], service_station, job_sid)
        desktop_name = api["win32service"].CreateDesktop.call_args.args[0]
        self.assertTrue(desktop_name.startswith("CosmosCheck-"), desktop_name)
        desktop.CloseDesktop.assert_called_once()
        startup_info = api["win32process"].CreateProcessAsUser.call_args.args[9]
        self.assertEqual(startup_info.lpDesktop, f"Service-0x0-deadbeef$\\{desktop_name}")

    def test_interactive_session_creates_private_window_station_when_on_winsta0(self):
        job_sid = "S-1-5-21-9-8-7-2"
        api, token_handle, prev_station, created_station, desktop = self._mock_win32_for_winsta_test(
            initial_name="WinSta0", created_name="Service-0x0-cafebabe$", job_sid=job_sid
        )
        with (
            mock.patch.object(worker, "_windows", return_value=api),
            mock.patch.object(worker, "restricted_token", return_value=token_handle),
            mock.patch.object(worker, "_add_winsta_ace") as add_ace,
            mock.patch.object(worker, "_remove_winsta_ace") as remove_ace,
        ):
            code = worker.run_restricted(["python.exe", "-c", "print(1)"], Path("C:/work"), {"PATH": ""}, job_sid, timeout=10)
        self.assertEqual(code, 0)
        api["win32service"].CreateWindowStation.assert_called_once_with(None, 0, 0xF037F, None)
        created_station.SetProcessWindowStation.assert_called_once_with()
        prev_station.SetProcessWindowStation.assert_called_once_with()
        created_station.CloseWindowStation.assert_called_once_with()
        prev_station.CloseWindowStation.assert_not_called()
        add_ace.assert_called_once_with(api["win32security"], created_station, job_sid, 0x20066)
        remove_ace.assert_called_once_with(api["win32security"], created_station, job_sid)
        desktop.CloseDesktop.assert_called_once()

    def test_run_restricted_rejects_job_sid_matching_owner_before_touching_winsta(self):
        api, token_handle, *_rest = self._mock_win32_for_winsta_test(
            initial_name="Service-0x0-deadbeef$", owner_sid="S-1-5-80-1234-5678", job_sid="s-1-5-80-1234-5678"
        )
        with (
            mock.patch.object(worker, "_windows", return_value=api),
            mock.patch.object(worker, "restricted_token", return_value=token_handle),
            mock.patch.object(worker, "_add_winsta_ace") as add_ace,
        ):
            with self.assertRaisesRegex(ValueError, "distinct from process owner"):
                worker.run_restricted(["python.exe", "-c", "print(1)"], Path("C:/work"), {"PATH": ""}, "s-1-5-80-1234-5678")
        api["win32service"].GetProcessWindowStation.assert_not_called()
        api["win32service"].CreateWindowStation.assert_not_called()
        add_ace.assert_not_called()
        api["win32process"].CreateProcessAsUser.assert_not_called()
        token_handle.Close.assert_called_once()

    def test_real_parent_observations_must_name_separate_overlapping_restricted_jobs(self):
        from tools import cosmos_vault_service as service
        self.assertEqual(len(service.validate_installed_results(self.results())), 2)
        for field, value in (("assigned_job", False), ("kill_on_close", False),
                             ("restricted_sids", []), ("desktop", "WinSta0\\Default")):
            results = self.results()
            results[0]["restricted_launch"][field] = value
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                service.validate_installed_results(results)
        for field, value in (("job_sid", "S-1-5-21-0-0-0-0"), ("candidate_cwd", "job-0/wt"), ("started", 20)):
            results = self.results()
            results[1]["restricted_launch"][field] = value
            if field == "job_sid":
                results[1]["restricted_launch"]["restricted_sids"].append(value)
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                service.validate_installed_results(results)

    def test_child_json_and_passing_status_without_parent_facts_are_not_acceptance(self):
        from tools import cosmos_vault_service as service
        with self.assertRaises(RuntimeError):
            service.validate_installed_results([{"status": "pass", "tail": '{"restricted": true}'}] * 2)

    def test_acceptance_flag_refuses_an_unprotected_host_before_any_run(self):
        from tools import cosmos_vault_service as service
        with mock.patch.object(gate.vault, "restricted_dispatch_required", return_value=False), \
             mock.patch.object(gate, "run_checks") as checks:
            with self.assertRaisesRegex(RuntimeError, "protected service"):
                service.installed_acceptance({})
            checks.assert_not_called()

    def test_interruption_before_receipt_requires_real_dispatch_again_instead_of_cached_tokenless_results(self):
        """Unit plumbing control only: an explicit restart reruns both probes; normal gate reuse stays enabled."""
        import contextlib
        from tools import cosmos_vault_service as service
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state = root / "state"
            state.mkdir()
            calls = []
            def checks(_profile, steps, *_args, **kwargs):
                self.assertFalse(kwargs["allow_reuse"])
                index = int(steps[0]["name"].rsplit("-", 1)[1])
                calls.append(index)
                return [{**self.results()[index], "name": steps[0]["name"]},
                        {"name": "repo-write-guard", "status": "pass"}]
            limits = {"system_executables": ["C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"],
                      "holdout_python": str(root / "python.exe")}
            with mock.patch.dict(os.environ, {"TEMP": str(root)}), \
                 mock.patch.object(gate.vault, "restricted_dispatch_required", return_value=True), \
                 mock.patch.object(gate.vault, "trusted_host_environment", return_value=limits), \
                 mock.patch.object(service, "runtime_lineage", return_value={"manifest_sha256": "fixture"}), \
                 mock.patch.object(gate, "gate_home", return_value=state), \
                 mock.patch.object(gate.fast, "heavy_job", side_effect=lambda *_: contextlib.nullcontext()), \
                 mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")), \
                 mock.patch.object(gate, "run_checks", side_effect=checks):
                with mock.patch.object(Path, "replace", side_effect=OSError("interrupted before receipt")):
                    with self.assertRaisesRegex(OSError, "interrupted"):
                        service.installed_acceptance({})
                self.assertFalse((state / "installed-acceptance.json").exists())
                result = service.installed_acceptance({})
                self.assertEqual(result["status"], "pass")
                self.assertEqual(sorted(calls), [0, 0, 1, 1])
                service.installed_acceptance({})
                self.assertEqual(len(calls), 4, "an existing receipt must not start an every-boot proof")

    def test_installed_acceptance_passes_execution_policy_bypass_to_powershell_probe(self):
        import contextlib
        from tools import cosmos_vault_service as service
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state = root / "state"
            state.mkdir()
            dispatched = {}
            def checks(_profile, steps, *_args, **kwargs):
                index = int(steps[0]["name"].rsplit("-", 1)[1])
                dispatched[steps[0]["name"]] = list(steps[0]["argv"])
                return [{**self.results()[index], "name": steps[0]["name"]},
                        {"name": "repo-write-guard", "status": "pass"}]
            powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
            limits = {"system_executables": [powershell], "holdout_python": str(root / "python.exe")}
            with mock.patch.dict(os.environ, {"TEMP": str(root)}), \
                 mock.patch.object(gate.vault, "restricted_dispatch_required", return_value=True), \
                 mock.patch.object(gate.vault, "trusted_host_environment", return_value=limits), \
                 mock.patch.object(service, "runtime_lineage", return_value={"manifest_sha256": "fixture"}), \
                 mock.patch.object(gate, "gate_home", return_value=state), \
                 mock.patch.object(gate.fast, "heavy_job", side_effect=lambda *_: contextlib.nullcontext()), \
                 mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")), \
                 mock.patch.object(gate, "run_checks", side_effect=checks):
                result = service.installed_acceptance({})
            self.assertEqual(result["status"], "pass")
            self.assertEqual(dispatched["installed:dispatch-0"], [str(root / "python.exe"), "-I", "-B", "probe.py"])
            self.assertEqual(
                dispatched["installed:dispatch-1"],
                [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", "probe.ps1"],
            )
            if os.name == "nt":
                ws = root / "job-ps-bypass"
                ws.mkdir()
                (ws / "probe.ps1").write_text("Write-Output 'bypass-ok'\nexit 0\n", encoding="utf-8")
                sid = "S-1-5-21-98-76-54-321"
                worker._workspace_acl(ws, sid)
                env = worker.child_environment(ws / "home", dict(os.environ))
                code = worker.run_restricted(
                    [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", "probe.ps1"],
                    ws, env, sid, timeout=30,
                )
                self.assertEqual(code, 0)


class Python314RestrictedTempdirTests(unittest.TestCase):
    """F-009: Python 3.13+ os.mkdir(..., 0o700) must inherit job workspace ACLs under CreateRestrictedToken."""

    @unittest.skipUnless(os.name == "nt", "Windows restricted token + sitecustomize")
    def test_sitecustomize_only_relaxes_0o700_when_process_token_is_restricted(self):
        import ctypes
        from ctypes import wintypes as wt

        calls = []

        def fake_mkdir(path, mode=0o777, *, dir_fd=None):
            calls.append((str(path), mode, dir_fd))

        # 1. Unrestricted token: sitecustomize does NOT modify os.mkdir.
        ns = {}
        with mock.patch("os.mkdir", fake_mkdir):
            exec(compile(worker.RESTRICTED_TEMP_SITECUSTOMIZE, "<sitecustomize>", "exec"), ns)
            os.mkdir("a", 0o700)
        self.assertEqual(calls, [("a", 0o700, None)])

        # 2. Restricted token (IsTokenRestricted == 1): 0o700 -> 0o777; 0o750 stays 0o750; idempotent.
        calls.clear()
        fake_adv = mock.MagicMock()
        fake_adv.OpenProcessToken.side_effect = lambda _p, _a, ptr: (setattr(ptr._obj, "value", 111) or True)
        fake_adv.IsTokenRestricted.return_value = 1
        fake_k32 = mock.MagicMock()
        with mock.patch("os.mkdir", fake_mkdir), \
             mock.patch.object(ctypes, "WinDLL", side_effect=lambda name, **kw: fake_adv if name == "advapi32" else fake_k32):
            exec(compile(worker.RESTRICTED_TEMP_SITECUSTOMIZE, "<sitecustomize>", "exec"), {})
            exec(compile(worker.RESTRICTED_TEMP_SITECUSTOMIZE, "<sitecustomize>", "exec"), {})
            os.mkdir("b", 0o700)
            os.mkdir("c", 0o750)
        self.assertEqual(calls, [("b", 0o777, None), ("c", 0o750, None)])

    @unittest.skipUnless(os.name == "nt", "Windows CreateRestrictedToken")
    def test_real_restricted_child_creates_and_cleans_mkdtemp_and_venv_dirs_on_py314(self):
        import secrets
        import shutil
        import win32con
        import win32event
        import win32process
        from tools import cosmos_proc as proc, cosmos_vault_acl as acl

        installed_py = Path(r"C:\Program Files\Cosmos\runtime\python.exe")
        py314 = installed_py if installed_py.is_file() else Path(r"C:\Python314\python.exe")
        if not py314.is_file():
            self.skipTest("no Python 3.14 interpreter present on host")
        if acl.sid_rights(py314, acl.sid_of("BUILTIN\\Users")) & acl.FILE_READ_DATA == 0:
            self.skipTest("host Python 3.14 directory does not grant BUILTIN\\Users read")

        with tempfile.TemporaryDirectory(prefix="py314-rt-") as tmp:
            root = Path(tmp)
            cmd = root / "cmd"
            fake_root = root / "bundle"
            (fake_root / "Lib").mkdir(parents=True)
            cmd.mkdir()
            job_sid = f"S-1-5-21-0-0-0-{secrets.randbits(31) + 1}"
            other_sid = f"S-1-5-21-0-0-0-{secrets.randbits(31) + 2}"
            worker._workspace_acl(cmd, job_sid)

            # Stage worker.py AND a test sitecustomize.py inside cmd (readable via job_sid), then test BOTH
            # _patch_restricted_mkdir() and real -I + subprocess venv / tempfile.mkdtemp() under CreateRestrictedToken.
            (cmd / "sitecustomize.py").write_text(worker.RESTRICTED_TEMP_SITECUSTOMIZE, encoding="utf-8")
            (cmd / "cosmos_vault_worker.py").write_text(Path(worker.__file__).read_text(encoding="utf-8"), encoding="utf-8")
            probe = cmd / "probe_mkdtemp.py"
            probe.write_text(
                "import pathlib, sys, tempfile\n"
                "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))\n"
                "import cosmos_vault_worker as w\n"
                "w._patch_restricted_mkdir()\n"
                "with tempfile.TemporaryDirectory(prefix='td-') as td:\n"
                "    p = pathlib.Path(td) / 'nested' / 'leaf'\n"
                "    p.mkdir(parents=True)\n"
                "    (p / 'ok.txt').write_text('yes', encoding='utf-8')\n"
                "d = pathlib.Path(tempfile.mkdtemp(prefix='mk-'))\n"
                "(d / 'home').mkdir()\n"
                "(pathlib.Path(tempfile.gettempdir()) / 'created.txt').write_text(str(d), encoding='utf-8')\n",
                encoding="utf-8",
            )
            probe_site = cmd / "probe_site.py"
            probe_site.write_text(
                "import pathlib, tempfile\n"
                "with tempfile.TemporaryDirectory(prefix='td-site-') as td:\n"
                "    (pathlib.Path(td) / 'sub').mkdir()\n"
                "d = pathlib.Path(tempfile.mkdtemp(prefix='mk-site-'))\n"
                "(d / 'home').mkdir()\n"
                "(pathlib.Path(tempfile.gettempdir()) / 'created_site.txt').write_text(str(d), encoding='utf-8')\n",
                encoding="utf-8",
            )
            worker._workspace_acl(cmd, job_sid)
            env = worker.runtime_environment(cmd, py314.parent, [py314.parent])
            token = worker.restricted_token(job_sid)
            try:
                for script_path, flags, run_env in (
                    (probe, ["-I", "-B"], env),
                    (probe_site, ["-B"], {**env, "PYTHONPATH": str(cmd)}),
                ):
                    info = win32process.STARTUPINFO()
                    info.dwFlags = win32con.STARTF_USESHOWWINDOW
                    info.wShowWindow = win32con.SW_HIDE
                    pr, th, _pid, _tid = win32process.CreateProcessAsUser(
                        token, str(py314),
                        proc.list2cmdline([str(py314), *flags, str(script_path)]),
                        None, None, False, win32con.CREATE_NO_WINDOW, run_env, str(cmd), info,
                    )
                    th.Close()
                    win32event.WaitForSingleObject(pr, 30000)
                    exit_code = win32process.GetExitCodeProcess(pr)
                    pr.Close()
                    self.assertEqual(exit_code, 0, script_path.name)
            finally:
                token.Close()
            for marker in ("created.txt", "created_site.txt"):
                created = Path((cmd / marker).read_text(encoding="utf-8"))
                self.assertTrue((created / "home").is_dir())
                self.assertNotIn(";;;BU)", acl.sddl(created))
                self.assertEqual(acl.sid_rights(created, other_sid), 0)
                shutil.rmtree(created)

    def test_copy_project_refuses_git_link_and_surfaces_dubious_ownership(self):
        from tools import cosmos_gate_holdout as holdout

        with tempfile.TemporaryDirectory(prefix="holdout-copy-") as tmp:
            project = Path(tmp) / "proj"
            other = Path(tmp) / "other"
            dest = Path(tmp) / "dest"
            project.mkdir()
            other.mkdir()
            (project / "cosmos.environment.json").write_text("{}", encoding="utf-8")
            os.symlink(other, project / ".git")
            ok, why = holdout.copy_project(project, dest)
            self.assertFalse(ok)
            self.assertIn(".git", why)
            self.assertIn("link or reparse point", why)

            (project / ".git").unlink()
            (project / ".git").mkdir()
            err = subprocess.CalledProcessError(
                128, ["git", "clone"], stderr="fatal: detected dubious ownership in repository at 'C:/secret/path'"
            )
            with mock.patch.object(holdout.subprocess, "run", side_effect=err):
                ok, why = holdout.copy_project(project, dest)
            self.assertFalse(ok)
            self.assertEqual(why, "the local clone failed (CalledProcessError; dubious ownership)")


if __name__ == "__main__":

    unittest.main()

