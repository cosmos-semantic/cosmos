"""X-008: the gate's runtime copy is origin's main, refreshed before each round (tools/cosmos_gate_runtime.py). Temporary
repositories only; the runtime folder is named by COSMOS_GATE_RUNTIME, so nothing touches the owner's gate home."""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools import cosmos_gate_runtime as runtime
from tools import cosmos_proc as subprocess

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t.invalid"}


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                          env={**os.environ, **ENV}, check=True)
    return done.stdout.strip()


class RuntimeCopyTests(unittest.TestCase):
    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-runtime-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.origin = temp / "origin.git"
        self.work = temp / "work"
        self.runtime_dir = temp / "runtime"
        git(temp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(temp, "init", "-q", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", str(self.origin))
        (self.work / "tools").mkdir()
        (self.work / "tools" / "gate.py").write_text("VERSION = 1\n", encoding="utf-8")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "gate v1")
        git(self.work, "push", "-q", "origin", "main")
        git(temp, "clone", "-q", str(self.origin), str(self.runtime_dir))
        patcher = mock.patch.dict(os.environ, {runtime.ENV: str(self.runtime_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def advance_main(self, text: str) -> str:
        (self.work / "tools" / "gate.py").write_text(text, encoding="utf-8")
        git(self.work, "commit", "-qam", "gate change")
        git(self.work, "push", "-q", "origin", "main")
        return git(self.work, "rev-parse", "HEAD")

    def test_refresh_moves_the_copy_to_origins_main(self):
        new_main = self.advance_main("VERSION = 2\n")
        self.assertEqual(runtime.refresh(self.runtime_dir), new_main)
        self.assertEqual((self.runtime_dir / "tools" / "gate.py").read_text(encoding="utf-8"), "VERSION = 2\n")

    def test_a_local_edit_in_the_copy_does_not_survive_a_refresh(self):
        (self.runtime_dir / "tools" / "gate.py").write_text("VERSION = 99  # a PR's edit\n", encoding="utf-8")
        head = runtime.refresh(self.runtime_dir)
        self.assertEqual(head, git(self.runtime_dir, "rev-parse", "origin/main"))
        self.assertEqual((self.runtime_dir / "tools" / "gate.py").read_text(encoding="utf-8"), "VERSION = 1\n")

    def test_the_copy_is_the_runtime_only_when_this_code_is_loaded_from_it(self):
        self.assertFalse(runtime.is_runtime(), "this checkout is not the runtime copy")
        with mock.patch.dict(os.environ, {runtime.ENV: str(runtime.code_root())}):
            self.assertTrue(runtime.is_runtime())

    def test_a_named_folder_that_is_not_a_clone_is_never_used(self):
        empty = self.runtime_dir.parent / "not-a-clone"
        empty.mkdir()
        with mock.patch.dict(os.environ, {runtime.ENV: str(empty)}):
            with self.assertRaises(RuntimeError):
                runtime.ensure_runtime(str(self.origin))


class OfflineStartupTests(unittest.TestCase):
    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-offline-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.origin = temp / "origin.git"
        self.work = temp / "work"
        self.runtime_dir = temp / "runtime"
        self.gate_home = temp / "gate-home"
        git(temp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(temp, "init", "-q", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", str(self.origin))
        (self.work / "tools").mkdir()
        (self.work / "tools" / "gate.py").write_text("VERSION = 1\n", encoding="utf-8")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "gate v1")
        git(self.work, "push", "-q", "origin", "main")
        git(temp, "clone", "-q", str(self.origin), str(self.runtime_dir))
        self.bad_remote = str(temp / "unreachable.git")
        git(self.runtime_dir, "remote", "set-url", "origin", self.bad_remote)
        patcher = mock.patch.dict(os.environ, {
            runtime.ENV: str(self.runtime_dir),
            "COSMOS_GATE_HOME": str(self.gate_home),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_refresh_raises_phase_specific_error(self):
        for failed in ("fetch", "checkout", "clean", "rev-parse"):
            calls = []

            def run(_folder, args):
                calls.append(args[0])
                if args[0] == failed:
                    raise RuntimeError("network down")
                return "abc1234"

            with self.subTest(phase=failed), mock.patch.object(runtime, "_git", side_effect=run):
                with self.assertRaises(runtime.RefreshFailure) as caught:
                    runtime.refresh(self.runtime_dir)
                self.assertEqual(caught.exception.phase, "head" if failed == "rev-parse" else failed)
                self.assertEqual(calls[-1], failed)

    def test_ensure_runtime_recovers_clean_existing_clone_only_when_allow_offline(self):
        with self.assertRaises(runtime.RefreshFailure) as caught:
            runtime.ensure_runtime(self.bad_remote)
        self.assertEqual(caught.exception.phase, "fetch")

        (self.runtime_dir / "tools" / "gate.py").write_text("DIRTY = True\n", encoding="utf-8")
        resolved = runtime.ensure_runtime(self.bad_remote, allow_offline=True)
        self.assertEqual(resolved, self.runtime_dir)
        self.assertEqual((self.runtime_dir / "tools" / "gate.py").read_text(encoding="utf-8"), "VERSION = 1\n")

    def test_ensure_running_starts_service_using_existing_clone_when_offline(self):
        from tools import cosmos_gate_service as service

        spawned = []
        with mock.patch.object(service, "running_pid", return_value=None), \
                mock.patch.object(service, "_write_profile"), \
                mock.patch.object(runtime, "source_for_repo", return_value=self.bad_remote), \
                mock.patch.object(service.subprocess, "Popen",
                                  side_effect=lambda *a, **k: spawned.append((a, k)) or SimpleNamespace(pid=4242)):
            started = service.ensure_running(python=os.sys.executable)
        self.assertEqual(started["state"], "started")
        self.assertEqual(started["pid"], 4242)
        self.assertEqual(spawned[0][1]["cwd"], str(self.runtime_dir))


class ServeNetworkResilienceTests(unittest.TestCase):
    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-serve-net-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.gate_home = temp / "gate-home"
        self.runtime_dir = temp / "runtime"
        self.runtime_dir.mkdir()
        self.profile = temp / "profile.json"
        self.profile.write_text('{"required": []}', encoding="utf-8")
        patcher = mock.patch.dict(os.environ, {
            runtime.ENV: str(self.runtime_dir),
            "COSMOS_GATE_HOME": str(self.gate_home),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_serve_loop_survives_startup_and_mid_loop_fetch_loss_without_judging(self):
        from tools import cosmos_gate as gate, cosmos_gate_service as service

        outcomes = [
            runtime.RefreshFailure("fetch", RuntimeError("git fetch failed: Could not resolve host")),
            "a" * 40,
            runtime.RefreshFailure("fetch", RuntimeError("git fetch failed: Empty reply from server")),
            "b" * 40,
        ]
        state = {"idx": 0}
        judged = []
        recorded = []
        relaunched = []
        out = io.StringIO()

        def next_refresh(_root):
            item = outcomes[state["idx"]]
            state["idx"] += 1
            if isinstance(item, Exception):
                raise item
            return item

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(runtime, "is_runtime", return_value=True))
            stack.enter_context(mock.patch.object(runtime, "head_of", return_value="a" * 40))
            stack.enter_context(mock.patch.object(runtime, "refresh", side_effect=next_refresh))
            stack.enter_context(mock.patch.object(service, "claim_pid"))
            stack.enter_context(mock.patch.object(service, "write_heartbeat"))
            stack.enter_context(mock.patch.object(service, "record_round", side_effect=recorded.append))
            stack.enter_context(mock.patch.object(gate.events, "record"))
            stack.enter_context(mock.patch.object(gate.time, "sleep"))
            stack.enter_context(mock.patch.object(gate, "forge_for", return_value=SimpleNamespace(repo=lambda: "o/r")))
            stack.enter_context(mock.patch.object(gate.fast, "heavy_job", side_effect=lambda *a: contextlib.nullcontext()))
            stack.enter_context(mock.patch.object(gate, "run_once", side_effect=lambda *a, **k: judged.append(state["idx"]) or []))
            stack.enter_context(mock.patch.object(gate.subprocess, "run",
                                                  side_effect=lambda argv, **k: relaunched.append(argv) or SimpleNamespace(returncode=0)))
            stack.enter_context(contextlib.redirect_stdout(out))
            code = gate.main(["serve", "--forge", "github", "--repo", "o/r", "--profile", str(self.profile),
                              "--interval-seconds", "0", "--max-rounds", "4"])

        self.assertEqual(code, 0)
        self.assertEqual(judged, [2], "judged only on the round where refresh succeeded at unchanged head")
        self.assertEqual(len(relaunched), 1, "relaunched when refresh later moved HEAD")
        self.assertIn("Could not resolve host", recorded[0][0]["error"])
        self.assertIn("Empty reply from server", recorded[2][0]["error"])

    def test_serve_loop_neither_judges_nor_relaunches_on_partial_clean_failure(self):
        from tools import cosmos_gate as gate, cosmos_gate_service as service

        outcomes = [
            runtime.RefreshFailure("clean", RuntimeError("permission denied")),
            "b" * 40,
        ]
        state = {"idx": 0}
        judged = []
        recorded = []
        relaunched = []

        def next_refresh(_root):
            item = outcomes[state["idx"]]
            state["idx"] += 1
            if isinstance(item, Exception):
                raise item
            return item

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(runtime, "is_runtime", return_value=True))
            stack.enter_context(mock.patch.object(runtime, "head_of", return_value="a" * 40))
            stack.enter_context(mock.patch.object(runtime, "refresh", side_effect=next_refresh))
            stack.enter_context(mock.patch.object(service, "claim_pid"))
            stack.enter_context(mock.patch.object(service, "write_heartbeat"))
            stack.enter_context(mock.patch.object(service, "record_round", side_effect=recorded.append))
            stack.enter_context(mock.patch.object(gate.events, "record"))
            stack.enter_context(mock.patch.object(gate.time, "sleep"))
            stack.enter_context(mock.patch.object(gate, "forge_for", return_value=SimpleNamespace(repo=lambda: "o/r")))
            stack.enter_context(mock.patch.object(gate.fast, "heavy_job", side_effect=lambda *a: contextlib.nullcontext()))
            stack.enter_context(mock.patch.object(gate, "run_once", side_effect=lambda *a, **k: judged.append(state["idx"]) or []))
            stack.enter_context(mock.patch.object(gate.subprocess, "run",
                                                  side_effect=lambda argv, **k: relaunched.append(argv) or SimpleNamespace(returncode=0)))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            code = gate.main(["serve", "--forge", "github", "--repo", "o/r", "--profile", str(self.profile),
                              "--interval-seconds", "0", "--max-rounds", "2"])

        self.assertEqual(code, 0)
        self.assertEqual(judged, [])
        self.assertEqual(len(relaunched), 1)
        self.assertIn("permission denied", recorded[0][0]["error"])

    def test_serve_startup_retries_when_runtime_clone_fails_offline_while_once_still_fails(self):
        from tools import cosmos_gate as gate, cosmos_gate_service as service

        attempts = {"count": 0}
        recorded = []
        relaunched = []

        def fake_ensure(_source, *, allow_offline=False):
            attempts["count"] += 1
            if not allow_offline:
                raise runtime.RefreshFailure("fetch", RuntimeError("offline"))
            if attempts["count"] == 1:
                raise RuntimeError("could not clone runtime copy: Could not resolve host")
            return self.runtime_dir

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(runtime, "is_runtime", return_value=False))
            stack.enter_context(mock.patch.object(runtime, "ensure_runtime", side_effect=fake_ensure))
            stack.enter_context(mock.patch.object(service, "claim_pid"))
            stack.enter_context(mock.patch.object(service, "record_round", side_effect=recorded.append))
            stack.enter_context(mock.patch.object(gate.time, "sleep"))
            stack.enter_context(mock.patch.object(gate.subprocess, "run",
                                                  side_effect=lambda argv, **k: relaunched.append(argv) or SimpleNamespace(returncode=0)))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

            with self.assertRaises(runtime.RefreshFailure):
                gate.main(["once", "--forge", "github", "--repo", "o/r"])

            attempts["count"] = 0
            code = gate.main(["serve", "--forge", "github", "--repo", "o/r", "--profile", str(self.profile),
                              "--interval-seconds", "0", "--max-rounds", "2"])
            self.assertEqual(code, 0)
            self.assertEqual(attempts["count"], 2)
            self.assertEqual(len(recorded), 1)
            self.assertIn("could not clone", recorded[0][0]["error"])
            self.assertEqual(len(relaunched), 1)
            self.assertIn("--max-rounds", relaunched[0])
            idx = relaunched[0].index("--max-rounds")
            self.assertEqual(relaunched[0][idx + 1], "1")

            # When offline across the whole --max-rounds budget at start-up, serve exits 0 without raising.
            recorded.clear()
            relaunched.clear()
            with mock.patch.object(runtime, "ensure_runtime",
                                   side_effect=RuntimeError("could not clone runtime copy: Could not resolve host")):
                exhausted = gate.main(["serve", "--forge", "github", "--repo", "o/r", "--profile", str(self.profile),
                                       "--interval-seconds", "0", "--max-rounds", "1"])

        self.assertEqual(exhausted, 0)
        self.assertEqual(len(recorded), 1)
        self.assertIn("Could not resolve host", recorded[0][0]["error"])
        self.assertEqual(len(relaunched), 0)


if __name__ == "__main__":
    unittest.main()
