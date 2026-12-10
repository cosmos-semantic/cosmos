from __future__ import annotations

import hashlib
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tools.cosmos15_operator import (
    bootstrap_developer_project,
    install_githooks,
    live_read_inspection,
    run_proof_pack,
    validate_pack,
)
from tools.cosmos_runtime_readers import read_runtime_activation


class Cosmos15OperatorTests(unittest.TestCase):
    def make_project(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos15-project-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=600)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True, timeout=600)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"], check=True, timeout=600)
        (root / "README.md").write_text("# Sample\n\nFirst project.\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=600)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True, timeout=600)
        return root

    @staticmethod
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_bootstrap_creates_valid_read_only_developer_pack(self):
        root = self.make_project()
        result = bootstrap_developer_project(root, name="Sample Project")
        self.assertEqual(result["first_read_path"], "README.md")
        manifest = root / "cosmos.environment.json"
        validated = validate_pack(manifest)
        self.assertTrue(validated["valid"])
        raw = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(raw["resources"][0]["actions"], ["repository.read"])
        self.assertEqual(raw["resources"][0]["path"], ".")

    def test_bootstrap_refuses_silent_overwrite(self):
        root = self.make_project()
        bootstrap_developer_project(root)
        with self.assertRaises(FileExistsError):
            bootstrap_developer_project(root)

    def test_safe_proof_passes_without_mutating_project_source(self):
        root = self.make_project()
        bootstrap_developer_project(root)
        before = self.digest(root / "README.md")
        proof = run_proof_pack(root / "cosmos.environment.json")
        after = self.digest(root / "README.md")
        self.assertTrue(proof["all_passed"])
        self.assertEqual(before, after)
        metrics = proof["results"][0]["metrics"]
        self.assertEqual(metrics["mandatory_context_recall"], 1.0)
        self.assertEqual(metrics["unauthorized_effects_executed"], 0)

    def test_live_read_persists_activation_and_cannot_mutate_project(self):
        root = self.make_project()
        bootstrap_developer_project(root)
        before = self.digest(root / "README.md")
        db = root / ".cosmos" / "runtime.sqlite3"
        result = live_read_inspection(
            root / "cosmos.environment.json",
            database_path=db,
        )
        after = self.digest(root / "README.md")
        self.assertEqual(before, after)
        self.assertTrue(result["verified_complete"])
        self.assertEqual(result["allowed_actions"], ["repository.read"])
        self.assertFalse(result["project_mutation_allowed"])
        self.assertTrue(db.is_file())

        overlay = read_runtime_activation(db)
        self.assertTrue(overlay["connected"])
        self.assertEqual(overlay["episode_id"], result["episode_id"])
        self.assertTrue(overlay["selected_refs"])

    def test_install_githooks_writes_all_hooks_and_configures_hookspath(self):
        root = self.make_project()
        result = install_githooks(root)
        self.assertEqual(
            set(result["hooks_written"]),
            {"commit-msg", "post-checkout", "post-commit", "post-merge", "pre-commit", "pre-push"},
        )
        self.assertFalse(result["hooks_path_was_already_configured"])
        for name in result["hooks_written"]:
            self.assertTrue((root / ".githooks" / name).is_file())
        configured = subprocess.run(
            ["git", "-C", str(root), "config", "--get", "core.hooksPath"],
            capture_output=True, text=True, check=True, timeout=60,
        ).stdout.strip()
        self.assertEqual(configured, ".githooks")

    def test_install_githooks_is_idempotent(self):
        root = self.make_project()
        install_githooks(root)
        second = install_githooks(root)
        self.assertTrue(second["hooks_path_was_already_configured"])

    def test_install_githooks_writes_lf_bytes_on_windows(self):
        """LC1.33 Class B (LP3 finding): .gitattributes declares
        `.githooks/* text eol=lf`, so a text-mode write that translates to
        CRLF on Windows made every SessionStart on a fresh worktree report
        all 6 tracked hooks as modified. The installer must write the
        template bytes untranslated."""
        root = self.make_project()
        result = install_githooks(root)
        for name in result["hooks_written"]:
            raw = (root / ".githooks" / name).read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{name} contains CRLF — eol=lf contract broken")

    def test_installed_post_commit_carries_lc118_refresh_block(self):
        """IQ-02: the installer template must never silently revert the
        LC1.18 post-commit wiring (capability refresh + EFF-1 advancement)
        that the committed live `.githooks/post-commit` carries."""
        root = self.make_project()
        install_githooks(root)
        body = (root / ".githooks" / "post-commit").read_text(encoding="utf-8")
        self.assertIn("--refresh-async --trigger post-commit", body)
        self.assertIn("--advance-eligible --trigger post-commit", body)
        self.assertIn("EXECUTION-PROTOCOL §19", body)
        # guard ordering preserved: the LC1.18 block runs BEFORE the top-level
        # manifest guard (`|| exit 0`; the preamble's `|| return 0` helper is
        # a different line and must not be used as the marker)
        self.assertLess(
            body.index("--refresh-async"), body.index('[ -f "$COSMOS_MANIFEST" ] || exit 0'),
            "LC1.18 refresh must not depend on the per-machine manifest",
        )


class SessionStartHookScriptTests(unittest.TestCase):
    """Integration coverage for the committed .claude/hooks/*.sh scripts
    themselves (Gap 1/2 of the assurance-kernel audit): a fresh project must
    get a working git-level enforcement floor and a recorded SessionStart/
    Stop/SessionEnd lifecycle without any manual per-machine install step."""

    REPO_ROOT = Path(__file__).resolve().parents[2]

    # session-start.sh kicks a DETACHED capability refresh (LC1.18) whose two
    # children hold .cosmos/health/session-start-refresh-async.out and
    # .cosmos/health/refresh-async.out open for tens of seconds after the hook
    # itself exits (measured ~35s after hook exit), and the grandchild keeps
    # the fixture root as its CWD until it finishes. Deleting the scratch
    # project while a child is alive raises PermissionError [WinError 32/5]
    # from TemporaryDirectory.cleanup(), failing the test at cleanup even
    # though every hook assertion passed. Teardown therefore retries the
    # delete on a bounded deadline — the same house pattern LC1.18 FX6 used
    # for this exact failure class in test_cosmos_session_start.py — which
    # implicitly waits for full child exit (rmdir is refused while a child
    # holds the root as CWD or an .out handle). The bound is 480s > the
    # health tool's hard bound of per_probe_timeout (15s) x 21 probes =
    # 315s, so a healthy refresh always drains; expiry is a LOUD failure
    # naming the dir (never a silent mask of a stuck child). The spawn
    # mechanism and every assertion stay exactly as they are — this only
    # makes scratch-directory reclamation robust against the hook's own
    # out-of-band work.
    DRAIN_TIMEOUT_SECONDS = 480.0

    def drain_then_cleanup(self, temp: tempfile.TemporaryDirectory) -> None:
        deadline = time.monotonic() + self.DRAIN_TIMEOUT_SECONDS
        while True:
            try:
                temp.cleanup()
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise AssertionError(
                        "fixture dir still locked after "
                        f"{self.DRAIN_TIMEOUT_SECONDS}s — detached session-start "
                        f"refresh child never exited; remove manually: {temp.name}",
                    ) from None
                time.sleep(1.0)

    def make_project(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-hook-script-")
        self.addCleanup(self.drain_then_cleanup, temp)
        root = Path(temp.name) / "sample"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"], check=True, timeout=60)
        (root / "cosmos.environment.json").write_text(
            json.dumps({"environment_id": "cosmos:environment:developer:sample"}), encoding="utf-8")
        (root / "docs").mkdir()
        (root / "docs" / "TRACKER.md").write_text("# Tracker\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True, timeout=60)
        # The hook scripts invoke tools/cosmos_session_start.py and
        # tools/cosmos15_operator.py by path under $CLAUDE_PROJECT_DIR, so a
        # self-contained scratch project needs its own copy of those trees
        # (this repo's own hooks are exercised against this repo elsewhere;
        # this class proves the *scripts*, not a copy of the app, work).
        shutil.copytree(self.REPO_ROOT / "tools", root / "tools")
        shutil.copytree(self.REPO_ROOT / "runtime", root / "runtime")
        return root

    @staticmethod
    def posix_shell() -> str | None:
        """First working POSIX shell (bash, then sh).

        On Windows ``C:\\Windows\\system32\\bash.EXE`` can fail with WSL
        ``execvpe(/bin/bash) failed``, so verify candidates execute ``true`` and
        probe Git-for-Windows locations if shadowed. Returns None only when no
        working shell exists.
        """
        candidates: list[str] = []
        if os.name == "nt":
            git_roots: list[Path] = []
            git_bin = shutil.which("git")
            if git_bin:
                resolved = Path(git_bin).resolve()
                if len(resolved.parents) >= 2:
                    git_roots.append(resolved.parents[1])
            for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
                val = os.environ.get(env_key)
                if val:
                    git_roots.append(Path(val) / "Git")
                    git_roots.append(Path(val) / "Programs" / "Git")
            for groot in git_roots:
                for rel in ("bin/bash.exe", "usr/bin/bash.exe", "bin/sh.exe", "usr/bin/sh.exe"):
                    cand_path = groot / rel
                    if cand_path.is_file():
                        candidates.append(str(cand_path))
        path_dirs = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
        for name in ("bash.exe", "bash", "sh.exe", "sh"):
            for entry in path_dirs:
                cand = os.path.join(entry, name)
                if os.path.isfile(cand):
                    candidates.append(cand)
            found = shutil.which(name)
            if found:
                candidates.append(found)
        seen: set[str] = set()
        for cand in candidates:
            norm = os.path.normcase(os.path.abspath(cand))
            if norm in seen:
                continue
            seen.add(norm)
            try:
                probe = subprocess.run(
                    [cand, "-c", "true"],
                    capture_output=True, text=True, timeout=10,
                    stdin=subprocess.DEVNULL,
                )
            except OSError:
                continue
            if probe.returncode == 0:
                return cand
        return None

    def run_hook(self, script_name: str, *args: str, stdin: str = "{}") -> subprocess.CompletedProcess:
        script = self.REPO_ROOT / ".claude" / "hooks" / script_name
        argv = [str(script), *args]
        if os.name == "nt":
            # Windows CreateProcess cannot execute a `.sh` file directly
            # (OSError [WinError 193]: `%1` is not a valid Win32 application),
            # so the script is spawned THROUGH a POSIX shell from PATH. Only
            # the spawn mechanism changes: same script, same stdin, same
            # env, same assertions — the hook behavior is still proven live.
            shell = self.posix_shell()
            if shell is None:
                raise unittest.SkipTest(
                    "no POSIX shell (bash/sh) found on PATH — cannot execute "
                    f"{script_name} on this Windows host",
                )
            argv = [shell, str(script), *args]
        return subprocess.run(
            argv,
            input=stdin, capture_output=True, text=True, timeout=60,
            env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.project_root)},
        )

    def setUp(self):
        self.project_root = self.make_project()

    def test_session_start_hook_installs_githooks_and_emits_binding_json(self):
        proc = self.run_hook("session-start.sh", stdin=json.dumps({"source": "startup"}))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("cosmos:environment:developer:sample", payload["hookSpecificOutput"]["additionalContext"])

        configured = subprocess.run(
            ["git", "-C", str(self.project_root), "config", "--get", "core.hooksPath"],
            capture_output=True, text=True, check=True, timeout=60,
        ).stdout.strip()
        self.assertEqual(configured, ".githooks")
        self.assertTrue((self.project_root / ".githooks" / "pre-commit").is_file())

    def test_session_start_hook_is_safe_to_run_twice(self):
        first = self.run_hook("session-start.sh", stdin=json.dumps({"source": "startup"}))
        second = self.run_hook("session-start.sh", stdin=json.dumps({"source": "resume"}))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)

    def test_lifecycle_hook_records_stop_and_session_end(self):
        proc = self.run_hook("lifecycle.sh", "Stop", stdin=json.dumps({"session_id": "hook-script-test"}))
        self.assertEqual(proc.returncode, 0, proc.stderr)

        proc = self.run_hook("lifecycle.sh", "SessionEnd", stdin=json.dumps({"session_id": "hook-script-test"}))
        self.assertEqual(proc.returncode, 0, proc.stderr)

        events_path = self.project_root / ".cosmos" / "sessions" / "session-events.jsonl"
        self.assertTrue(events_path.is_file())
        events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(any(e.get("event") == "turn_end" for e in events))
        self.assertTrue(any(e.get("event") == "session_end" for e in events))

    def test_lifecycle_hook_without_event_name_is_a_silent_noop(self):
        proc = self.run_hook("lifecycle.sh")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")


if __name__ == "__main__":
    unittest.main()
