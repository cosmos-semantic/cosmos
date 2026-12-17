"""F-009 entry-point regressions: the six reproduced failures, each reproduced through a REAL entry point.

A helper-level test proves a function; these prove the command a user (or the installed service) actually runs:
``python -m tools.cosmos_gate once --forge local`` (the judging service), ``python -m tools.cosmos_gate
approve-profile`` / ``approve`` (the owner's terminal), ``python -m tools.cosmos_gate_holdout <spec>`` (the holdout
parent) and ``python -m tools.cosmos_vault status`` (the vault's own entry point).

Every case runs the command as a subprocess against a disposable gate home and a throwaway bare repository, or drives
the real evaluator path against one, so what is tested is the process's exit status and the records it writes, not an
internal helper. The positive controls require the command to SUCCEED.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Optional
from unittest import mock

from runtime.tests.gate_local_support import isolated_gate_env

REPO = Path(__file__).resolve().parents[2]
NEWLINE = chr(10)

# A self-contained candidate binder (stdlib only): the judged candidate's own tools/cosmos_bind.py, exactly what a
# candidate worktree carries. The isolated child imports it from the disposable copy, so the fixture proves the
# candidate's binder ran — not this checkout's.
SYNTHETIC_CANDIDATE_BINDER = (
    "import json\n"
    "from pathlib import Path\n"
    "\n"
    "\n"
    "def bind(project, task):\n"
    "    memory = Path(project) / 'cosmos-memory.jsonl'\n"
    "    items = [json.loads(line) for line in memory.read_text(encoding='utf-8').splitlines() if line.strip()]\n"
    "    return {'status': 'success', 'items': items, 'anchors': items, 'excluded': {'count': 0, 'reasons': {}}}\n"
)

PROFILE_A = {
    "strict": False,
    "required": [
        {"name": "compile", "class": "compile", "always": True,
         "argv": ["python", "-m", "compileall", "-q", "tools"]},
        {"name": "demo:m2_attach", "class": "demo", "always": True,
         "argv": ["python", "-c", "pass"]},
        {"name": "repo-write-guard", "class": "guard", "always": True},
    ],
    "holdout": {"cases_file": "holdout/cases.json"},
    "real_projects": [],
    "budget_seconds": 3600,
}

PROFILE_CUT = json.loads(json.dumps(PROFILE_A))
PROFILE_CUT["budget_seconds"] = 60
PROFILE_CUT["required"] = [step for step in PROFILE_CUT["required"] if step["name"] != "demo:m2_attach"]


_ENTRY_TEMPLATE: tuple[Path, Path] | None = None


def _entry_template() -> tuple[Path, Path]:
    global _ENTRY_TEMPLATE
    if _ENTRY_TEMPLATE is not None and _ENTRY_TEMPLATE[0].is_dir() and _ENTRY_TEMPLATE[1].is_dir():
        return _ENTRY_TEMPLATE
    import atexit
    root = Path(tempfile.mkdtemp(prefix="cosmos-entry-tpl-"))
    atexit.register(shutil.rmtree, root, True)
    tpl_origin = root / "origin.git"
    tpl_work = root / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(tpl_origin)], capture_output=True,
                   timeout=300, check=True)
    subprocess.run(["git", "clone", "-q", str(tpl_origin), str(tpl_work)], capture_output=True,
                   timeout=300, check=True)
    (tpl_work / "README.md").write_text("fixture" + NEWLINE, encoding="utf-8")
    # the throwaway repository carries a real backlog AND a proof script, because the gate reads both from the PR's
    # own head and the built-in backlog/category checks judge them honestly
    backlog = tpl_work / "docs" / "backlog.json"
    backlog.parent.mkdir(parents=True, exist_ok=True)
    backlog.write_text(json.dumps({"items": [
        {"id": "F-009", "kind": "feature", "status": "open", "title": "Cosmos Vault: tamper-proof gate rules",
         "now_possible": "No AI can change the gate rules.",
         "proof": "python prove.py"}]}), encoding="utf-8")
    (tpl_work / "prove.py").write_text("print('CHECK SUCCEEDED')" + NEWLINE, encoding="utf-8")
    for argv in (["add", "."],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                  "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "seed"],
                 ["push", "-q", "origin", "HEAD:refs/heads/main"],
                 ["remote", "set-url", "origin", "__ORIGIN_PLACEHOLDER__"]):
        done = subprocess.run(["git", "-C", str(tpl_work), *argv], capture_output=True, text=True,
                              timeout=300)
        if done.returncode != 0:
            raise AssertionError(done.stderr)
    _ENTRY_TEMPLATE = (tpl_origin, tpl_work)
    return _ENTRY_TEMPLATE


class EntryPointCase(unittest.TestCase):
    """A disposable gate home, a throwaway bare repository and a real PR branch, so the real commands run against them."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-entry-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "gate-home"
        self.home.mkdir()
        self.origin = self.root / "origin.git"
        self.work = self.root / "work"
        tpl_origin, tpl_work = _entry_template()
        shutil.copytree(tpl_origin, self.origin)
        shutil.copytree(tpl_work, self.work)
        cfg = self.work / ".git" / "config"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("__ORIGIN_PLACEHOLDER__", self.origin.as_posix()),
                       encoding="utf-8")
        # X-031: the gate subprocesses record events; without COSMOS_EVENTS_FILE they would append to the owner's real log
        self.environment = {**os.environ, **isolated_gate_env(
            self.home, COSMOS_VAULT_HOME="", COSMOS_VAULT_PROTECTED_ROOT="", PYTHONPATH=str(REPO))}

    def git(self, *argv: str, cwd: Path) -> None:
        done = subprocess.run(["git", "-C", str(cwd), *argv], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)

    def branch(self, name: str) -> Path:
        """A PR branch with one change, pushed so the local forge sees it as a real head."""
        work = self.root / f"pr-{name}"
        shutil.copytree(self.work, work)
        self.git("checkout", "-q", "-b", name, cwd=work)
        (work / "change.txt").write_text(f"a change on {name}{NEWLINE}", encoding="utf-8")
        self.git("add", ".", cwd=work)
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", name, cwd=work)
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{name}", cwd=work)
        return work

    def head(self, name: str) -> str:
        return subprocess.run(["git", "--git-dir", str(self.origin), "rev-parse", f"refs/heads/{name}"],
                              capture_output=True, text=True, timeout=120, check=True).stdout.strip()

    def records(self, number: int, sha: str, body: Optional[str] = None) -> Path:
        """The local forge's PR record file: an open PR, by the owner, labelled for the gate, with a capability claim
        and every changed file declared by category (so the built-in backlog and category checks judge it honestly)."""
        path = self.root / "prs.json"
        if body is None:
            body = NEWLINE.join(["Backlog: F-009", "Now possible: a demo proves it.",
                                 "Proof: python -m unittest runtime.tests.test_cosmos_vault",
                                 "Code-features: change.txt"])
        payload = {"owner": "owner-user", "statuses": {}, "comments": [], "merged": [],
                   "prs": [{"number": number, "title": f"PR {number}", "state": "open",
                            "head_ref": f"pr-{number}", "head_sha": sha,
                            "base_repo": "owner/repo", "author": "owner-user", "labels": ["cosmos-gate"],
                            "body": body, "draft": False}]}
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def gate(self, *extra: str) -> subprocess.CompletedProcess:
        """The judging service's entry point, against the throwaway repository."""
        return subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_gate", "once", "--forge", "local",
                               "--origin", str(self.origin), "--records", str(self.root / "prs.json"), *extra],
                              cwd=str(REPO), env=self.environment, capture_output=True, text=True, timeout=900)

    def cli(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_gate", *argv],
                              cwd=str(REPO), env=self.environment, capture_output=True, text=True, timeout=300)

    def state(self) -> dict:
        path = self.home / "state.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def stored_baseline(self):
        from tools import cosmos_vault as vault
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            return vault.read_baseline(vault.rules_home(Path(self.home)))

    def stored_baseline_bytes(self) -> bytes:
        from tools import cosmos_vault as vault
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            path = vault.baseline_path(vault.rules_home(Path(self.home)))
            return path.read_bytes() if path.is_file() else b""


class ApprovalCommandTest(EntryPointCase):
    """The owner's terminal, at its real entry point: the commands that write authority records."""

    def test_approve_profile_records_the_approval_the_gate_then_reads(self):
        """The command (not the helper) writes the approval record, through the vault's locked transaction."""
        profile_path = self.root / "profile.json"
        profile_path.write_text(json.dumps(PROFILE_A), encoding="utf-8")
        done = self.cli("approve-profile", "--by", "entry-owner", "--profile", str(profile_path),
                        "--forge", "local", "--origin", str(self.origin), "--records", str(self.root / "prs.json"))
        self.assertEqual(done.returncode, 0, done.stderr)
        record = json.loads(done.stdout)["approved_profile"]
        self.assertEqual(record["by"], "entry-owner")
        repo = record["repo"]
        from tools import cosmos_gate as gate
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            self.assertTrue(gate.profile_approved(repo, record["sha256"]))
            self.assertEqual(gate.approved_profile_content(repo), PROFILE_A)

    def test_approve_pr_head_records_the_head_the_gate_then_reads(self):
        work = self.branch("pr-1")
        sha = self.head("pr-1")
        self.records(1, sha)
        done = self.cli("approve", "1", "--sha", sha, "--by", "entry-reviewer",
                        "--forge", "local", "--origin", str(self.origin), "--records", str(self.root / "prs.json"))
        self.assertEqual(done.returncode, 0, done.stderr)
        from tools import cosmos_gate as gate
        repo = str(self.origin)  # the local forge names a repository by its origin path
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            self.assertEqual(gate.approved_sha_for(repo, 1), sha)


class BaselineAuthorityEntryPointsTest(EntryPointCase):
    """The acceptance decision, driven through the gate's own evaluator and the vault's decision, not a helper."""

    def stage(self, profile, dry_run: bool = False):
        from tools import cosmos_gate as gate
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            return gate.profile_stage("owner/repo", profile, dry_run)

    def test_the_first_owner_approval_writes_a_baseline_chain(self):
        """Reproduced failure 3, through the evaluator's real path: the first profile's acceptance records a link, so the
        next profile is judged against it (the old code reported acceptance with nothing stored)."""
        from tools import cosmos_gate as gate
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            gate.approve_profile("owner/repo", gate.profile_hash(PROFILE_A), "demo-owner", content=PROFILE_A)
        _sha, approved, _problems, refusals, _state = self.stage(PROFILE_A)
        self.assertTrue(approved, " ".join(refusals))
        stored = self.stored_baseline()
        self.assertEqual(stored["chain"], 1)
        self.assertEqual(stored["by"], "demo-owner")
        stronger = json.loads(json.dumps(PROFILE_A))
        stronger["budget_seconds"] = 4200
        _sha, approved, _problems, refusals, _state = self.stage(stronger)
        self.assertTrue(approved, " ".join(refusals))
        self.assertEqual(self.stored_baseline()["chain"], 2)

    def test_an_initial_weaker_migration_runs_as_an_override_and_never_below_the_floor(self):
        """Reproduced failure 4, through the vault's decision as the gate runs it: an empty chain plus the owner's
        content and a live profile weaker than it (the old code crashed)."""
        from tools import cosmos_gate as gate
        from tools import cosmos_vault as vault
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            root = vault.rules_home(Path(self.home))
            decision = vault.acceptance(root, PROFILE_CUT, approved_by="demo-owner", approved_content=PROFILE_A)
        self.assertTrue(decision["accepted"], decision["detail"])
        self.assertTrue(decision["owner_override"], decision)
        stored = self.stored_baseline()
        self.assertEqual(stored["chain"], 1)  # the first link is the floor, never the weaker profile
        self.assertIn("never below the migration floor", decision["detail"])

    def test_an_older_approval_does_not_authorize_a_later_weakening(self):
        """Reproduced failure 5, through the evaluator: owner A, automatic A+, then A again - the same old approval
        does not replay, so the weaker profile it carries is refused. The approval is provably OLDER than the link the
        chain reached, so the tie rule (two events inside one second, where the owner's approval stands) cannot apply."""
        from tools import cosmos_gate as gate
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            gate.approve_profile("owner/repo", gate.profile_hash(PROFILE_A), "demo-owner", content=PROFILE_A)
            time.sleep(1.2)  # the chain's link is later than the approval, provably
        self.stage(PROFILE_A)  # the first link, by the owner
        stronger = json.loads(json.dumps(PROFILE_A))
        stronger["budget_seconds"] = 4200
        _sha, approved, _problems, refusals, _state = self.stage(stronger)
        self.assertTrue(approved, " ".join(refusals))  # automatic A+
        _sha, approved, _problems, refusals, _state = self.stage(PROFILE_A)  # A again, no new owner approval
        self.assertFalse(approved, "an approval the chain has moved past replayed")
        # the decision the gate runs for every valid profile is the vault's acceptance: it refuses the replay, and it
        # names the alternative the owner's terminal provides
        from tools import cosmos_vault as vault
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            decision = vault.acceptance(vault.rules_home(Path(self.home)), PROFILE_A,
                                        approved_by="demo-owner", approved_content=PROFILE_A)
        self.assertFalse(decision["accepted"])
        self.assertIn("owner approval is required", decision["detail"])
        self.assertEqual(self.stored_baseline()["accepted_sha256"], gate.profile_hash(stronger))

    def test_a_refused_profile_and_a_dry_run_mutate_no_authority_record(self):
        from tools import cosmos_gate as gate
        from tools import cosmos_vault as vault
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            gate.approve_profile("owner/repo", gate.profile_hash(PROFILE_A), "demo-owner", content=PROFILE_A)
            self.stage(PROFILE_A)
            stronger = json.loads(json.dumps(PROFILE_A))
            stronger["budget_seconds"] = 4200
            self.stage(stronger)
            before_approvals = vault.approvals_path(self.home).read_bytes()
            before_baseline = self.stored_baseline_bytes()
        _sha, approved, _problems, refusals, _state = self.stage(PROFILE_CUT)
        self.assertFalse(approved)
        _sha, _approved, _problems, dry_refusals, _state = self.stage(PROFILE_CUT, dry_run=True)
        self.assertFalse(_approved)
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="")):
            self.assertEqual(vault.approvals_path(self.home).read_bytes(), before_approvals)
        self.assertEqual(self.stored_baseline_bytes(), before_baseline)


class InstallationAndHoldoutEntryPointsTest(EntryPointCase):
    """Reproduced failures 6, 7, 2 and 1, each at the entry point that owns them."""

    def test_a_holdout_parent_that_exits_nonzero_with_positive_counters_is_a_gate_failure(self):
        """Reproduced failure 7, at the evaluator's own path over a real parent process result."""
        from tools import cosmos_gate as gate
        temp = tempfile.TemporaryDirectory(prefix="cosmos-entry-parent-")
        self.addCleanup(temp.cleanup)
        cache = Path(temp.name) / "cache"
        cache.mkdir()
        worktree = Path(temp.name) / "wt"
        (worktree / "tools").mkdir(parents=True)
        summary = json.dumps({"ran": 2, "passed": 2, "failed": 0, "blocked": 0, "skipped": 0})
        with mock.patch.object(gate.subprocess, "run", return_value=mock.Mock(returncode=7, stdout=summary, stderr="")):
            result = gate.run_builtin("holdout", "required", {"cases": []}, worktree, time.time() + 60, cache)
        self.assertEqual(result["status"], "fail")
        self.assertIn("exited 7", result["tail"])

    def test_a_malformed_parent_summary_is_a_gate_failure(self):
        from tools import cosmos_gate as gate
        temp = tempfile.TemporaryDirectory(prefix="cosmos-entry-parent-")
        self.addCleanup(temp.cleanup)
        cache = Path(temp.name) / "cache"
        cache.mkdir()
        worktree = Path(temp.name) / "wt"
        (worktree / "tools").mkdir(parents=True)
        with mock.patch.object(gate.subprocess, "run",
                               return_value=mock.Mock(returncode=0, stdout="not json at all", stderr="")):
            result = gate.run_builtin("holdout", "required", {"cases": []}, worktree, time.time() + 60, cache)
        self.assertEqual(result["status"], "fail")

    def test_a_holdout_parent_command_refuses_a_linked_project_input(self):
        """Reproduced failure 2, at the holdout parent's own entry point: a linked project input is refused, the case
        fails, and the private canary never reaches the parent's output."""
        project = self.root / "project"
        project.mkdir()
        (project / "cosmos.environment.json").write_text('{"world": "fixture"}' + NEWLINE, encoding="utf-8")
        self.git("init", "-q", cwd=project)
        self.git("add", ".", cwd=project)
        self.git("-c", "user.name=t", "-c", "user.email=t@e.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture", cwd=project)
        canary = "PRIVATE-CANARY-entry-8812"
        private = self.root / "private.txt"
        private.write_text(canary, encoding="utf-8")
        (project / "cosmos.environment.json").unlink()
        os.symlink(private, project / "cosmos.environment.json")
        spec = {"cases": [{"id": "linked", "kind": "binding", "project": str(project), "task": "t",
                           "expect": ["x"]}],
                "projects": [], "candidate_root": str(self.root)}
        path = self.root / "spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        done = subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_gate_holdout", str(path)],
                              cwd=str(REPO), env=self.environment, capture_output=True, text=True, timeout=600)
        counts = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(counts["failed"], 1)
        self.assertIn("link or reparse point", " ".join(counts["reasons"]))
        self.assertNotIn(canary, done.stdout + done.stderr)

    def test_a_holdout_parent_command_passes_a_plain_project(self):
        """The positive control at the same entry point: an attached project is copied and bound, and the summary says
        so - the command succeeds (a control that only asserted "nothing was refused" would prove nothing)."""
        project = self.root / "plain"
        project.mkdir()
        self.git("init", "-q", cwd=project)
        (project / "README.md").write_text("# plain fixture" + NEWLINE, encoding="utf-8")
        self.git("add", ".", cwd=project)
        self.git("-c", "user.name=t", "-c", "user.email=t@e.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture", cwd=project)
        attached = subprocess.run([sys.executable, "-B", "-m", "tools.cosmos", "init", str(project)],
                                  cwd=str(REPO), env=self.environment, capture_output=True, text=True, timeout=600)
        self.assertEqual(attached.returncode, 0, attached.stderr[-300:])
        remembered = subprocess.run([sys.executable, "-B", "-c",
                                     "import sys; from tools import cosmos_memory as m; "
                                     "m.remember(sys.argv[1], 'Refunds are allowed only within 14 days of purchase.', "
                                     "kind='decision', about=['refund'])", str(project)],
                                    cwd=str(REPO), env=self.environment, capture_output=True, text=True, timeout=300)
        self.assertEqual(remembered.returncode, 0, remembered.stderr[-300:])
        # the candidate's tools/ (a worktree the parent copies from): the gate names the PR worktree and the CANDIDATE's
        # binder is what runs, so this fixture is a self-contained candidate binder (stdlib only: the isolated child
        # cannot import the host's site-packages, which is exactly the disposable-repository property R09 establishes).
        candidate = self.root / "wt"
        (candidate / "tools").mkdir(parents=True, exist_ok=True)
        (candidate / "tools" / "__init__.py").write_text("", encoding="utf-8")
        (candidate / "tools" / "cosmos_bind.py").write_text(
            "import json\n"
            "from pathlib import Path\n"
            "\n"
            "\n"
            "def bind(project, task):\n"
            "    memory = Path(project) / 'cosmos-memory.jsonl'\n"
            "    items = [json.loads(line) for line in memory.read_text(encoding='utf-8').splitlines() if line.strip()]\n"
            "    return {'status': 'success', 'items': items, 'anchors': items, 'excluded': {'count': 0, 'reasons': {}}}\n",
            encoding="utf-8")
        spec = {"cases": [{"id": "plain", "kind": "binding", "project": str(project),
                           "task": "state the refund policy", "expect": ["14 days"]}],
                "projects": [], "candidate_root": str(candidate)}
        path = self.root / "spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        done = subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_gate_holdout", str(path)],
                              cwd=str(REPO), env=self.environment, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-300:])
        counts = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"]), (1, 1, 0), counts)

    def test_a_legacy_cases_specification_without_candidate_root_succeeds_from_the_candidate_s_cwd(self):
        """The legacy holdout invocation (reproduced failure at 046b27fc): a specification with ``cases`` and no
        ``candidate_root``, judged with the candidate's cwd as the working directory. The holdout command must find
        the candidate's tools/ through the historical cwd fallback, run the candidate's own binder from a disposable
        copy, and pass — never report "the candidate's tools/ could not be found"."""
        candidate, project = self._legacy_holdout_fixtures("cases-spec")
        spec = {"cases": [{"id": "legacy-cases", "kind": "binding", "project": str(project),
                           "task": "state the refund policy", "expect": ["14 days"]}],
                "projects": []}
        path = self.root / "legacy-cases-spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        done = subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_gate_holdout", str(path)],
                              cwd=str(candidate), env=self.environment, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-300:])
        counts = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"], counts["skipped"]),
                         (1, 1, 0, 0, 0), counts)
        self.assertEqual(counts["dispatch"], "historical (no installation)", counts)
        self.assertEqual(counts["reasons"], [], counts)

    def test_a_legacy_projects_specification_without_candidate_root_succeeds_from_the_candidate_s_cwd(self):
        """The other legacy specification form: ``projects`` entries (name/path/task/expect) with no ``candidate_root``,
        judged from the candidate's cwd. The projects form is expanded by the holdout command itself and must pass the
        same way the cases form does."""
        candidate, project = self._legacy_holdout_fixtures("projects-spec")
        spec = {"cases": [],
                "projects": [{"name": "legacy-projects", "path": str(project),
                              "task": "state the refund policy", "expect": ["14 days"]}]}
        path = self.root / "legacy-projects-spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        done = subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_gate_holdout", str(path)],
                              cwd=str(candidate), env=self.environment, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-300:])
        counts = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual((counts["ran"], counts["passed"], counts["failed"], counts["blocked"], counts["skipped"]),
                         (1, 1, 0, 0, 0), counts)
        self.assertEqual(counts["dispatch"], "historical (no installation)", counts)
        self.assertEqual(counts["reasons"], [], counts)

    def _legacy_holdout_fixtures(self, name: str) -> tuple[Path, Path]:
        """A synthetic candidate tree (its tools/ holds only the candidate's own binder) and an attached project with one
        remembered decision: exactly what a legacy holdout invocation judges when its specification carries no
        ``candidate_root``. The module is resolved from this checkout through PYTHONPATH while the candidate's cwd
        supplies the tools/ the cwd fallback copies."""
        project = self.root / f"{name}-project"
        project.mkdir()
        self.git("init", "-q", cwd=project)
        (project / "cosmos.environment.json").write_text('{"world": "fixture"}' + NEWLINE, encoding="utf-8")
        (project / "cosmos-memory.jsonl").write_text(json.dumps(
            {"ref": "refund-policy", "kind": "decision",
             "statement": "Refunds are allowed only within 14 days of purchase.",
             "about": ["refund"], "source": "policy"}) + NEWLINE, encoding="utf-8")
        self.git("add", ".", cwd=project)
        self.git("-c", "user.name=t", "-c", "user.email=t@e.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture", cwd=project)
        candidate = self.root / f"{name}-candidate"
        (candidate / "tools").mkdir(parents=True)
        (candidate / "tools" / "cosmos_bind.py").write_text(SYNTHETIC_CANDIDATE_BINDER, encoding="utf-8")
        return candidate, project

    def test_a_broken_installation_is_refused_before_any_acceptance_is_recorded(self):
        """Reproduced failure 6, at the vault's own entry point: a declared protected root with no manifest fails
        closed, and nothing is recorded on the way through."""
        from tools import cosmos_vault as vault
        empty = self.root / "declared"
        empty.mkdir()
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="",
                                                           COSMOS_VAULT_PROTECTED_ROOT=str(empty))):
            with self.assertRaises(vault.InstallationError):
                vault.installation_config()
            state = vault.status(Path(self.home))
        self.assertEqual(state["state"], "broken")
        self.assertIn("incomplete installation", " ".join(state["findings"]))
        self.assertEqual(vault.baseline_summary(Path(self.home))["state"], "absent")

    def test_a_broken_installation_refuses_the_profile_stage_without_recording_an_acceptance(self):
        """Reproduced failure 6, at the evaluator's entry point: the gate refuses the profile (the vault is broken) and
        the acceptance is never recorded - the old code ran the acceptance first and stored a chain."""
        from tools import cosmos_gate as gate
        empty = self.root / "declared"
        empty.mkdir()
        with mock.patch.dict(os.environ, isolated_gate_env(self.home, COSMOS_VAULT_HOME="",
                                                           COSMOS_VAULT_PROTECTED_ROOT=str(empty))):
            from tools import cosmos_vault as vault
            with self.assertRaises(vault.InstallationError):
                vault.installation_config()
            _sha, approved, _problems, refusals, state = gate.profile_stage("owner/repo", PROFILE_A, False)
        self.assertFalse(approved)
        self.assertTrue(refusals, "a broken installation produced no refusal")
        self.assertEqual(state["state"], "broken")
        self.assertEqual(self.stored_baseline_bytes(), b"")

    def test_the_judging_service_runs_a_real_pr_and_records_its_verdict(self):
        """The judging service at its own entry point, over a real PR in a throwaway repository with a real installed
        profile: it runs the required checks, refuses the trust-path change, and records the verdict - never silently."""
        profile = self.root / "profile.json"
        profile.write_text(json.dumps({"strict": False,
                                       "required": [{"name": "compile", "class": "compile", "always": True,
                                                     "argv": [sys.executable, "-m", "compileall", "-q", "tools"]}],
                                       "advisory": [], "holdout": None, "real_projects": [],
                                       "budget_seconds": 600}), encoding="utf-8")
        # the PR changes the gate's own trust path, so the judge must refuse it before any check runs (X-008)
        clone = self.branch("pr-3")
        (clone / "tools").mkdir(exist_ok=True)
        (clone / "tools" / "cosmos_gate.py").write_text("# a change to the judge's own code" + NEWLINE, encoding="utf-8")
        clone_tools_declared = True
        self.git("add", ".", cwd=clone)
        self.git("-c", "user.name=t", "-c", "user.email=t@e.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-q", "-m", "trust path", cwd=clone)
        self.git("push", "-q", "origin", "HEAD:refs/heads/pr-3", cwd=clone)
        sha = self.head("pr-3")
        self.records(3, sha)
        result = self.gate("--profile", str(profile))
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        recorded = self.state().get(f"{self.origin}#3")
        self.assertIsNotNone(recorded, "the judging service recorded no verdict for the real PR")
        self.assertEqual(recorded["verdict"], "failure", recorded.get("reasons"))
        self.assertTrue(any("needs owner approval" in reason for reason in recorded.get("reasons") or []),
                        recorded.get("reasons"))

    def test_a_valid_pr_is_judged_and_merged_by_the_service(self):
        """The positive control at the judging service's own entry point (review item 5): a PR that is not a trust-path
        change, with a capability claim, must have its required checks RUN, PASS, and the service must MERGE it. A
        control that merely asserts "some verdict was recorded" proves nothing."""
        clone = self.branch("pr-4")
        (clone / "probe.txt").write_text("the PR's own change" + NEWLINE, encoding="utf-8")
        self.git("add", ".", cwd=clone)
        self.git("-c", "user.name=t", "-c", "user.email=t@e.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-q", "-m", "a harmless change", cwd=clone)
        self.git("push", "-q", "origin", "HEAD:refs/heads/pr-4", cwd=clone)
        sha = self.head("pr-4")
        self.records(4, sha, body=NEWLINE.join([
            "Backlog: F-009", "Now possible: a judge runs a real PR and merges it.",
            "Proof: python prove.py",
            "Code-features: change.txt, probe.txt"]))
        # the profile's required check is the PR's own proof script: a real, executed, passing check
        profile = self.root / "profile.json"
        profile.write_text(json.dumps({"strict": False,
                                       "required": [{"name": "test:probe", "class": "test", "always": True,
                                                     "argv": [sys.executable, "prove.py"]}],
                                       "advisory": [], "holdout": None, "real_projects": [],
                                       "budget_seconds": 600}), encoding="utf-8")
        # the owner approves the first profile from their own terminal (F-009's rule), so the gate may run it. This
        # fixture's terminal is this process with the agent markers cleared - the approval is the reviewer's authority,
        # and the fixture is a throwaway home.
        terminal = {**self.environment}
        for marker in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            terminal.pop(marker, None)
        approved = subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_gate", "approve-profile", "--by", "fixture-owner",
                                   "--profile", str(profile), "--forge", "local", "--origin", str(self.origin),
                                   "--records", str(self.root / "prs.json")],
                                  cwd=str(REPO), env=terminal, capture_output=True, text=True, timeout=300)
        self.assertEqual(approved.returncode, 0, approved.stderr[-300:])
        result = self.gate("--profile", str(profile))
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        reports = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
        report = next((item for item in reports if item.get("pr") == 4), None)
        self.assertIsNotNone(report, f"the judging service reported nothing for the PR: {result.stdout[-300:]}")
        self.assertEqual(report.get("sha"), sha[:12], "the judging service judged a different head")
        self.assertNotIn("skipped", report, "the PR was skipped instead of judged")
        # the checks actually ran and passed: the recorded verdict is a success and the merge is the service's own act
        recorded = self.state().get(f"{self.origin}#4")
        self.assertIsNotNone(recorded, "the judging service recorded no verdict for the real PR")
        self.assertEqual(recorded["verdict"], "success", recorded["reasons"])
        self.assertTrue(report.get("merged"), f"the judging service did not merge the passing PR: {report}")
        # the merge is real: main carries the PR's head as a merge parent (the gate merges --no-ff), and the PR is closed
        parents = subprocess.run(["git", "--git-dir", str(self.origin), "log", "-1", "--format=%P", "refs/heads/main"],
                                 capture_output=True, text=True, timeout=120, check=True).stdout.split()
        self.assertIn(sha, parents, "main's merge commit does not carry the PR's head")
        # and the forge records the PR as merged (the local forge has no PR to close, so its record is the truth)
        records = json.loads((self.root / "prs.json").read_text(encoding="utf-8"))
        self.assertEqual(next(item for item in records["prs"] if item["number"] == 4)["state"], "merged")
        self.assertTrue(any(item["pr"] == 4 for item in records["merged"]), records["merged"])
        # the check's own execution is in the evidence the service recorded (not merely a verdict): the published
        # evidence names the check, its class and its result, and the merge it produced
        evidence = self.home / "evidence"
        recorded = [path for path in evidence.rglob("*.md") if path.is_file()] if evidence.is_dir() else []
        self.assertTrue(recorded, "the judging service published no evidence")
        text = recorded[-1].read_text(encoding="utf-8", errors="replace")
        self.assertIn("Verdict: success", text)
        self.assertIn("test:probe", text, "the required check the service ran is not named in its evidence")


@unittest.skipUnless(os.name == "nt", "the Windows ACL entry point; the Linux distinct-identity proof is the Docker leg")
class GroupPermissionEntryPointTest(EntryPointCase):
    """Reproduced failure 1, at the vault's own entry point: a group read-only DACL that grants the agent user write is
    reported as reachable, by the command the gate runs to ask the operating system."""

    def test_status_reports_a_user_grant_the_group_does_not_hold(self):
        from tools import cosmos_vault_acl as acl
        from tools import cosmos_vault_install as installation
        agent_group = acl.sid_of(installation.AGENT_GROUP)
        with tempfile.TemporaryDirectory(prefix="cosmos-entry-acl-") as directory:
            store = Path(directory) / "baseline"
            store.mkdir()
            user = acl.current_user_sid()
            dacl = ("D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)"
                    f"(A;OICI;FRFX;;;{agent_group})(A;OICI;FA;;;{user})")
            import contextlib
            with contextlib.ExitStack() as sealed:
                sealed.enter_context(acl.SealedTree(store, sddl=lambda s, is_dir, path: dacl))
                result = subprocess.run([sys.executable, "-B", "-m", "tools.cosmos_vault", "status",
                                         "--home", str(Path(directory))], cwd=str(REPO), env=self.environment,
                                        capture_output=True, text=True, timeout=300)
            # the vault's entry point reports the reachable store (its exit status names the state, its JSON names why)
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            self.assertEqual(report["state"], "broken")
            self.assertTrue(any("baseline" in finding for finding in report["findings"]), report["findings"])


class NonElevatedVaultPolicyTests(unittest.TestCase):
    """Owner directive (2026-11-25): no Windows elevated SCM/cutover ceremony or untestable scripts."""

    def test_elevated_windows_cutover_scripts_are_removed(self):
        for rel in (
            "scripts/vault/f009_build_and_verify.ps1",
            "scripts/vault/f009_verify_bundle_inventory.py",
            "scripts/vault/f009_cutover.ps1",
        ):
            self.assertFalse((REPO / rel).exists(), f"elevated ceremony script must not exist: {rel}")

    def test_vault_packet_documents_non_elevated_automated_proofs_without_elevated_ceremony(self):
        text = (REPO / "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md").read_text(encoding="utf-8")
        for required in (
            "demo:vault_linux",
            "demo:vault",
            "demo:vault_trust_readiness",
            "test:test_cosmos_vault",
            "cosmos-owner",
            "cosmos-svc",
            "cosmos-agent",
        ):
            self.assertIn(required, text, f"vault operations doc missing non-elevated proof reference: {required}")
        for forbidden in (
            "OWNER-FINAL-ACTION.ps1.txt",
            "$cutover =",
            "$provision =",
            "$dockerGrant =",
            "$dockerRestore =",
            'StartService("CosmosGateVault")',
            "f009_build_and_verify.ps1",
            "f009_verify_bundle_inventory.py",
            "f009_cutover.ps1",
        ):
            self.assertNotIn(forbidden, text, f"elevated Windows ceremony must be removed: {forbidden}")


class BundleCurrentHeadProvenanceTests(unittest.TestCase):
    def test_self_consistent_stale_bundle_fails_actual_demo_before_execution(self):
        import hashlib
        from tools import cosmos_vault_install as installation
        with tempfile.TemporaryDirectory(prefix="cosmos-stale-public-bundle-") as directory:
            root = Path(directory)
            bundle = root / "bundle"
            modules = ("cosmos_gate", "cosmos_gate_holdout", "cosmos_gate_linux", "cosmos_vault",
                       "cosmos_vault_worker", "cosmos_vault_service", "cosmos_vault_install",
                       "cosmos_vault_acl", "cosmos_vault_bundle")
            destination = bundle / "Lib/site-packages/tools"
            destination.mkdir(parents=True)
            for module in modules:
                shutil.copyfile(REPO / "tools" / (module + ".py"), destination / (module + ".py"))
            (destination / "cosmos_gate_linux.py").write_text("# stale trusted parent from an earlier wheel\n")
            (bundle / "python.exe").write_bytes(b"this artifact must never execute")
            (bundle / "Lib/os.py").write_text("# public inventory fixture, never executed\n")
            for number in range(105):
                (bundle / f"public-{number}.txt").write_text("public fixture")
            files = installation.inventory(bundle)
            digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            (root / "build-evidence.json").write_text(json.dumps({"tree_sha256": digest}))
            done = subprocess.run([sys.executable, "-B", str(REPO / "scripts/demo/vault_bundle.py"),
                                   "--bundle", str(bundle)], cwd=REPO, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
            self.assertIn("FAIL  bundle provenance is verified", done.stdout)
            self.assertIn("cosmos_gate_linux.py (differs from this checkout)", done.stdout)
            self.assertNotIn("PASS  the bundle carries its own interpreter", done.stdout)


class TrustedLinuxParentTests(unittest.TestCase):
    """Public temp/fake-CLI controls, not Docker or installed service acceptance."""

    def test_real_installation_packet_updates_select_original_vault_checks(self):
        from tools import cosmos_gate as gate, cosmos_gate_service as service
        selected = gate.select_steps(service.strict_profile(sys.executable),
                                     ["docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"])
        expected = {"test:test_cosmos_vault", "test:test_cosmos_vault_worker", "test:test_cosmos_vault_entry_points",
                    "demo:vault", "demo:vault_bundle", "demo:vault_linux"}
        self.assertTrue(expected.issubset({step["name"] for step in selected if step["kind"] == "required"}))

    def test_fixed_parent_protocol_keeps_host_authority_out_of_candidate(self):
        import hashlib
        from tools import cosmos_gate as gate, cosmos_gate_linux as linux, cosmos_vault as vault, cosmos_vault_acl as acl
        with tempfile.TemporaryDirectory(prefix="cosmos-linux-parent-test-") as directory:
            root = Path(directory)
            cli, plugin = root / "docker.exe", root / "plugins/docker-buildx.exe"
            cli.write_bytes(b"public fake docker")
            plugin.parent.mkdir()
            plugin.write_bytes(b"public fake buildx")
            candidate = root / "source"
            (candidate / "scripts/demo").mkdir(parents=True)
            (candidate / "Dockerfile.vault").write_text("FROM public-test\n")
            (candidate / "scripts/demo/vault_linux.sh").write_text("echo PASS owner\n")
            (candidate / ".git").mkdir()
            (candidate / ".git/config").write_text("must not enter Docker context")
            fake = root / "fake.py"
            fake.write_text("import pathlib,sys\n"
                            "a=sys.argv[1:]\n"
                            "if 'build' in a: pathlib.Path(a[a.index('--iidfile')+1]).write_text('sha256:'+'a'*64)\n"
                            "if 'run' in a: print('PASS owner; PASS service; PASS agent')\n")
            environment = {"COSMOS_VAULT_DOCKER_EXECUTABLE": str(cli),
                           "COSMOS_VAULT_DOCKER_SHA256": hashlib.sha256(cli.read_bytes()).hexdigest(),
                           "COSMOS_VAULT_DOCKER_BUILDX": str(plugin),
                           "COSMOS_VAULT_DOCKER_BUILDX_SHA256": hashlib.sha256(plugin.read_bytes()).hexdigest(),
                           "COSMOS_VAULT_DOCKER_HOST": "npipe:////./pipe/public-test-engine",
                           "COSMOS_VAULT_PROTECTED_ROOT": str(root),
                           "COSMOS_VAULT_AGENT_SID": "public-test-agent", "GH_TOKEN": "must-not-cross"}
            launched, original = [], subprocess.Popen

            def fake_cli(argv, **kwargs):
                config = Path(argv[argv.index("--config") + 1])
                self.assertEqual(json.loads((config / "config.json").read_text()),
                                 {"cliPluginsExtraDirs": [str(plugin.parent)]})
                self.assertNotIn("GH_TOKEN", kwargs["env"])
                self.assertNotIn("COSMOS_GATE_HOME", kwargs["env"])
                self.assertFalse((Path(kwargs["cwd"]) / ".git").exists())
                launched.append(list(argv))
                return original([sys.executable, "-B", str(fake), *argv[1:]], **kwargs)

            with mock.patch.dict(os.environ, environment), \
                    mock.patch.object(vault, "trusted_anchors", return_value=(root / "Cosmos",)), \
                    mock.patch.object(vault, "agent_mask", return_value=(0, None)), \
                    mock.patch.object(vault, "trusted_owner_sids", return_value=("SY",)), \
                    mock.patch.object(vault, "restricted_dispatch_required", return_value=True), \
                    mock.patch.object(gate, "gate_home", return_value=root / "gate"), \
                    mock.patch.object(acl, "owner_sid", return_value="SY"), \
                    mock.patch.object(linux.proc, "Popen", side_effect=fake_cli):
                dispatched = gate.run_step({"name": "demo:vault_linux", "kind": "required",
                                             "argv": [sys.executable, "scripts/demo/vault_linux_demo.py"]}, candidate, 30)
                self.assertEqual(dispatched["status"], "pass", dispatched)
                result = json.loads((Path(dispatched["trusted_linux_evidence"]) / "result.json").read_text())
            self.assertEqual(result["status"], "pass", result)
            self.assertEqual(["build", "run", "rm", "image"], [a[5] for a in launched])
            self.assertEqual(launched[1][-1], "sha256:" + "a" * 64)
            own_tag = launched[0][launched[0].index("-t") + 1]
            self.assertEqual(launched[-1][-1], own_tag)
            self.assertNotEqual(launched[-1][-1], result["image"], "never delete an existing image by shared IID")
            self.assertTrue(own_tag.startswith("cosmos-vault-proof-"))
            self.assertFalse(any(arg in {"--mount", "--volume", "-v", "--privileged", "--volumes-from"}
                                 for argv in launched for arg in argv))
            self.assertTrue((Path(result["evidence"]) / "run.txt").is_file())

    def test_capture_read_errors_fail_closed_even_when_cli_exits_zero(self):
        import io
        from tools import cosmos_gate_linux as linux

        class Broken(io.BytesIO):
            def read(self, count):
                raise OSError("public test capture error")

        child = mock.Mock(pid=1234, stdout=Broken(), stderr=io.BytesIO(b"PASS misleading"))
        child.wait.return_value = 0
        with mock.patch.object(linux.proc, "Popen", return_value=child), \
                mock.patch.object(linux.proc, "kill_tree") as kill:
            with self.assertRaisesRegex(RuntimeError, "capture failed"):
                linux._command(["public-fake-cli"], {}, Path.cwd(), time.monotonic() + 10)
            kill.assert_called_once_with(1234)

    def test_parent_dispatch_cannot_be_selected_with_arbitrary_argv(self):
        from tools import cosmos_gate_linux as linux
        from tools import cosmos_gate as gate
        step = {"name": "demo:vault_linux", "kind": "required",
                "argv": [sys.executable, "scripts/demo/vault_linux_demo.py", "--skip-build"]}
        with mock.patch.object(gate.vault, "restricted_dispatch_required", return_value=True), \
                mock.patch.object(linux, "run") as run:
            result = gate.run_step(step, Path.cwd(), 10)
        self.assertEqual(result["status"], "fail")
        run.assert_not_called()

    def test_docker_cli_outside_complete_runtime_bundle_is_refused(self):
        from tools import cosmos_gate_linux as linux
        with tempfile.TemporaryDirectory(prefix="cosmos-docker-outside-public-") as directory:
            root = Path(directory)
            cli, plugin = root / "docker.exe", root / "docker-buildx.exe"
            cli.write_text("public fake")
            plugin.write_text("public fake")
            with mock.patch.dict(os.environ, {"COSMOS_VAULT_DOCKER_EXECUTABLE": str(cli),
                    "COSMOS_VAULT_DOCKER_BUILDX": str(plugin),
                    "COSMOS_VAULT_PROTECTED_ROOT": str(root / "different-runtime"),
                    "COSMOS_VAULT_DOCKER_HOST": "npipe:////./pipe/public-test-engine"}), \
                    mock.patch.object(linux.proc, "Popen") as launched:
                result = linux.run(root, 10, root / "evidence")
            self.assertEqual(result["status"], "fail")
            self.assertIn("inside the complete protected runtime bundle", result["tail"])
            launched.assert_not_called()


class LinuxDemoDeadlineTests(unittest.TestCase):
    """demo:vault_linux bounds its own work inside the gate's check cap: the image build, the container run and the
    removal of a container still running share one deadline, each Docker client is stopped together with every process
    it started, a stall names its phase with everything said so far, and the identity controls still decide the result.
    (At 8bb9a0c the gate's 2400 s cap ended the check with no output after the build stalled; the demo's own limits were
    1800 s for the build plus 1800 s for the run.) Docker is simulated: each call takes simulated time, and a call that
    outlives its timeout costs the launcher's whole bounded stop as well."""

    PARTIAL_BUILD = "#3 [internal] load metadata for docker.io/library/python\n"

    def setUp(self):
        import importlib.util
        from types import SimpleNamespace
        from tools import cosmos_gate_service as service
        spec = importlib.util.spec_from_file_location("vault_linux_demo_under_test",
                                                      REPO / "scripts" / "demo" / "vault_linux_demo.py")
        self.demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.demo)
        temp = tempfile.TemporaryDirectory(prefix="cosmos-vault-linux-demo-")
        self.addCleanup(temp.cleanup)
        self.report = Path(temp.name)
        self.cap = float(next(step for step in service.strict_profile()["required"]
                              if step["name"] == "demo:vault_linux")["timeout_s"])
        self.now, self.calls, self.behaviour = 1000.0, [], {}
        fake_process = SimpleNamespace(run=self.fake_run, DEVNULL=subprocess.DEVNULL,
                                       TimeoutExpired=subprocess.TimeoutExpired,
                                       CompletedProcess=subprocess.CompletedProcess)
        for name, value in (("subprocess", fake_process),
                            ("time", SimpleNamespace(monotonic=lambda: self.now, time=time.time)),
                            ("tempfile", SimpleNamespace(mkdtemp=lambda prefix="": str(self.report))),
                            ("shutil", SimpleNamespace(which=lambda name: "docker"))):
            patcher = mock.patch.object(self.demo, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_run(self, argv, **kwargs):
        self.calls.append((list(argv), dict(kwargs)))
        timeout = kwargs.get("timeout")
        if timeout is None:
            raise AssertionError(f"a Docker call without a timeout: {argv}")
        seconds, stdout, stderr, code = self.behaviour[argv[1]]
        if seconds > timeout:  # outlives its timeout: the launcher stops the tree (bounded) and reports what was said
            self.now += timeout + subprocess.OWNED_TREE_GRACE_S
            raise subprocess.TimeoutExpired(argv, timeout, output=stdout, stderr=stderr)
        self.now += seconds
        return subprocess.CompletedProcess(argv, code, stdout, stderr)

    def main(self) -> tuple[int, str, float]:
        import contextlib
        import io
        out, started = io.StringIO(), self.now
        with mock.patch.object(sys, "argv", ["vault_linux_demo.py"]), contextlib.redirect_stdout(out):
            code = self.demo.main()
        return code, out.getvalue(), self.now - started

    def assert_bounded_and_owned(self, elapsed: float) -> None:
        self.assertLess(elapsed, self.cap, "the demo's own work outlived the gate's check cap")
        for argv, kwargs in self.calls:
            self.assertIs(kwargs.get("stop_owned_tree_on_timeout"), True, f"{argv} would leave its tree behind")

    def results(self) -> list[dict]:
        return json.loads((self.report / "results.json").read_text(encoding="utf-8"))

    def test_a_stalled_build_is_reported_by_the_demo_inside_the_cap(self):
        self.behaviour = {"build": (10_000.0, "", self.PARTIAL_BUILD, 0)}
        code, out, elapsed = self.main()
        self.assertEqual(code, 1)
        self.assert_bounded_and_owned(elapsed)
        self.assertEqual([argv[1] for argv, _ in self.calls], ["build"])
        self.assertIn("PHASE build: timed out", out)
        self.assertIn("load metadata for docker.io/library/python", out)
        self.assertEqual((self.report / "build.stderr.txt").read_text(encoding="utf-8"), self.PARTIAL_BUILD)
        self.assertEqual(self.results()[0]["outcome"], "timed out")

    def test_a_slow_build_and_a_stalled_container_share_one_deadline_and_the_container_is_removed(self):
        self.behaviour = {"build": (2000.0, "built\n", "", 0), "run": (10_000.0, "PASS partial\n", "", 0),
                          "rm": (1.0, "", "", 0)}
        code, out, elapsed = self.main()
        self.assertEqual(code, 1)
        self.assert_bounded_and_owned(elapsed)
        self.assertEqual([argv[1] for argv, _ in self.calls], ["build", "run", "rm"])
        run_argv, rm_argv = self.calls[1][0], self.calls[2][0]
        self.assertEqual(rm_argv[-1], run_argv[run_argv.index("--name") + 1], "the stalled container is not the one removed")
        self.assertIn("PHASE run: timed out", out)
        self.assertEqual([row["outcome"] for row in self.results()], ["exited", "timed out", "exited"])

    def test_a_proof_keeps_complete_separate_streams_and_native_results(self):
        proof = "PASS owner writes approvals\nPASS agent is denied the baseline\nPASS service reads the holdout\n"
        self.behaviour = {"build": (40.0, "built\n", "#1 build log\n", 0), "run": (20.0, proof, "a warning\n", 0)}
        code, out, elapsed = self.main()
        self.assertEqual(code, 0)
        self.assert_bounded_and_owned(elapsed)
        self.assertIn("SUMMARY 3 passed, 0 failed, 3 of them identity controls", out)
        self.assertEqual((self.report / "run.stdout.txt").read_text(encoding="utf-8"), proof)
        self.assertEqual((self.report / "run.stderr.txt").read_text(encoding="utf-8"), "a warning\n")
        self.assertEqual((self.report / "build.stderr.txt").read_text(encoding="utf-8"), "#1 build log\n")
        self.assertEqual([(row["phase"], row["native_exit"]) for row in self.results()], [("build", 0), ("run", 0)])

    def test_a_failed_control_or_a_failed_container_still_fails_the_demo(self):
        for stdout, container_exit in (("PASS owner writes approvals\nFAIL agent wrote the baseline\n", 0),
                                       ("PASS owner writes approvals\n", 3)):
            with self.subTest(container_exit=container_exit):
                self.calls = []
                self.behaviour = {"build": (40.0, "", "", 0), "run": (20.0, stdout, "", container_exit)}
                code, _, elapsed = self.main()
                self.assertEqual(code, 1)
                self.assert_bounded_and_owned(elapsed)

    def test_the_deadline_fits_inside_the_cap_with_every_bounded_stop(self):
        self.assertLess(self.demo.DEADLINE_S + 2 * subprocess.OWNED_TREE_GRACE_S + 60, self.cap)

    def test_the_base_image_is_pinned_by_digest(self):
        recipe = (REPO / "Dockerfile.vault").read_text(encoding="utf-8").splitlines()
        self.assertRegex(next(line for line in recipe if line.startswith("FROM ")),
                         r"^FROM python:3\.14-slim@sha256:[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
