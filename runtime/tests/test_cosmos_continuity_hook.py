"""Tests for the unblockable Cosmos continuity hook wrapper (UserPromptSubmit, X-114).

Proves that:
1. Recreates today's failure: settings.local.json pointing at an older Cosmos copy
   lacking the continuity subcommand (which exits 2 and blocked the owner) is run
   through the wrapper, exits 0, outputs a single-line note, and never blocks the owner.
2. Missing wrapper file (simulating rollback where settings are newer than the Cosmos copy):
   installed command uses an inline launcher that detects the missing file, exits 0 with
   a single-line note, and never blocks the owner.
3. Missing command: exits 0 with a single-line note.
4. Crashing script (exception / exit code 1): exits 0 with a single-line note.
5. Timing out script (hung process): kills child, exits 0 with a single-line note.
6. Successful continuity output passes through unaltered.
7. tools/cosmos_session_start.py install/uninstall correctly wires and unwires the hook.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_proc as subprocess
from tools import cosmos_continuity_wrapper as wrapper
from tools import cosmos_session_start as session
from runtime.cosmos_runtime.continuity import handoff

WRAPPER_SCRIPT = REPO_ROOT / "tools" / "cosmos_continuity_wrapper.py"
SESSION_SCRIPT = REPO_ROOT / "tools" / "cosmos_session_start.py"


class TestCosmosContinuityHook(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp(prefix="test_continuity_hook_")
        self.project_path = Path(self.temp_dir).resolve()

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_recreates_today_failure_and_prevents_blocking(self) -> None:
        """Recreate today's failure (settings pointing at a Cosmos copy without the continuity command).

        Without the wrapper: the old copy exits 2 on 'continuity', which causes Claude Code
        to abort prompt submission and block the owner.
        With the wrapper: the hook exits 0 with a single-line note and allows prompt submission.
        """
        # 1. Create a mock older Cosmos copy (e.g. f1367ef from September 2026) lacking 'continuity'
        old_cosmos_dir = self.project_path / "mock_old_cosmos" / "tools"
        old_cosmos_dir.mkdir(parents=True, exist_ok=True)
        old_session_start = old_cosmos_dir / "cosmos_session_start.py"
        old_session_start.write_text(
            '"""Cosmos SessionStart binding (legacy copy without continuity subcommand)."""\n'
            "import sys\n"
            "args = sys.argv[1:]\n"
            'if args and args[0] in ("hook", "bind", "brief"):\n'
            '    sys.stdout.write("legacy ok\\n")\n'
            "    sys.exit(0)\n"
            "# Unknown subcommand (such as 'continuity') prints usage and exits 2 (today's failure)\n"
            "print(__doc__)\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )

        # 2. Verify that running the unwrapped old command reproduces the blocking exit code 2
        unwrapped_cmd = [
            sys.executable,
            str(old_session_start),
            "continuity",
            "--root",
            str(self.project_path),
        ]
        unwrapped_run = subprocess.run(
            unwrapped_cmd,
            input='{"hook_event_name": "UserPromptSubmit"}',
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(
            unwrapped_run.returncode,
            2,
            "Unwrapped legacy script must exit 2 to accurately recreate today's failure",
        )

        # 3. Wire settings.local.json through the launcher and wrapper pointing at the older Cosmos copy
        target_cmd = (
            f'"{Path(sys.executable).as_posix()}" "{old_session_start.as_posix()}" '
            f'continuity --root "{self.project_path.as_posix()}"'
        )
        wrapped_hook_cmd = (
            f'"{Path(sys.executable).as_posix()}" -I -c "{session.CONTINUITY_LAUNCHER}" '
            f'"{WRAPPER_SCRIPT.as_posix()}" {target_cmd}'
        )

        settings_path = self.project_path / ".claude" / "settings.local.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(
            json.dumps({
                "hooks": {
                    "UserPromptSubmit": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": wrapped_hook_cmd,
                                    "timeout": 30,
                                }
                            ]
                        }
                    ]
                }
            }, indent=2),
            encoding="utf-8",
        )

        # 4. Simulate Claude Code running the hook from settings.local.json
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        installed_cmd = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]

        run = subprocess.run(
            installed_cmd,
            input='{"session_id": "test-session", "hook_event_name": "UserPromptSubmit"}',
            shell=True,
            capture_output=True,
            text=True,
            timeout=10,
        )

        # MUST exit 0: if it were non-zero, the message would be blocked!
        self.assertEqual(
            run.returncode,
            0,
            f"Wrapper must exit 0 and never block the owner, but exited with {run.returncode}",
        )

        # Validate single-line failure note in hookSpecificOutput
        payload = json.loads(run.stdout)
        self.assertIn("hookSpecificOutput", payload)
        output = payload["hookSpecificOutput"]
        self.assertEqual(output.get("hookEventName"), "UserPromptSubmit")
        context = output.get("additionalContext", "")
        self.assertNotIn("\n", context, "Context must only be a single line")
        self.assertNotIn("\r", context, "Context must not contain carriage returns")
        self.assertIn("Cosmos continuity unavailable", context)
        self.assertIn("code 2", context)

    def test_missing_wrapper_simulating_rollback_does_not_block(self) -> None:
        """Simulate a rollback where settings are newer than the Cosmos copy and the wrapper file is deleted.

        Asserts that the exact installed hook command from settings.local.json:
        1. Exits with returncode 0 (does not exit 2 or block the owner).
        2. Outputs valid UserPromptSubmit hookSpecificOutput JSON.
        3. Contains a single-line note indicating the wrapper is unavailable.
        """
        # 1. Install the hook in a temporary project
        settings_path = session.install(self.project_path)
        self.assertTrue(settings_path.is_file())
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        installed_cmd = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]

        # 2. Point to a temp wrapper file that is deleted to simulate a rollback
        fake_cosmos = self.project_path / "fake_cosmos" / "tools"
        fake_cosmos.mkdir(parents=True, exist_ok=True)
        fake_wrapper = fake_cosmos / "cosmos_continuity_wrapper.py"
        fake_wrapper.write_text("# placeholder", encoding="utf-8")

        cmd_pointing_to_fake = installed_cmd.replace(
            session._wrapper_path().as_posix(),
            fake_wrapper.as_posix(),
        )

        # Delete the wrapper file to simulate a rollback to an older Cosmos copy
        fake_wrapper.unlink()
        self.assertFalse(fake_wrapper.exists())

        # 3. Run the exact installed command
        run = subprocess.run(
            cmd_pointing_to_fake,
            input='{"session_id": "s1", "hook_event_name": "UserPromptSubmit"}',
            shell=True,
            capture_output=True,
            text=True,
            timeout=10,
        )

        # 4. Assert exit code 0 and unblocked message
        self.assertEqual(
            run.returncode,
            0,
            f"Command must exit 0 even if wrapper is deleted/missing, got {run.returncode}",
        )
        payload = json.loads(run.stdout)
        self.assertIn("hookSpecificOutput", payload)
        output = payload["hookSpecificOutput"]
        self.assertEqual(output.get("hookEventName"), "UserPromptSubmit")
        context = output.get("additionalContext", "")
        self.assertNotIn("\n", context, "Context must only be a single line")
        self.assertNotIn("\r", context)
        self.assertIn("Cosmos continuity unavailable", context)
        self.assertIn("wrapper missing", context)

    def test_wrapper_exit2_and_exception_do_not_block(self) -> None:
        """Run the exact installed command with a wrapper that raises SystemExit(2), and one that
        raises an exception, and assert exit code 0 both times without blocking the owner."""
        # 1. Install the hook in a temporary project
        settings_path = session.install(self.project_path)
        self.assertTrue(settings_path.is_file())
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        installed_cmd = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]

        fake_cosmos = self.project_path / "fake_cosmos_err" / "tools"
        fake_cosmos.mkdir(parents=True, exist_ok=True)

        # Part A: Wrapper that raises SystemExit(2)
        wrapper_exit2 = fake_cosmos / "wrapper_exit2.py"
        wrapper_exit2.write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
        cmd_exit2 = installed_cmd.replace(
            session._wrapper_path().as_posix(),
            wrapper_exit2.as_posix(),
        )
        run_exit2 = subprocess.run(
            cmd_exit2,
            input='{"session_id": "s1", "hook_event_name": "UserPromptSubmit"}',
            shell=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(
            run_exit2.returncode,
            0,
            f"Exact installed command must exit 0 when wrapper raises SystemExit(2), got {run_exit2.returncode}",
        )
        payload2 = json.loads(run_exit2.stdout)
        self.assertIn("hookSpecificOutput", payload2)
        ctx2 = payload2["hookSpecificOutput"].get("additionalContext", "")
        self.assertNotIn("\n", ctx2, "Context must only be a single line")
        self.assertIn("Cosmos continuity unavailable", ctx2)
        self.assertIn("2", ctx2)

        # Part B: Wrapper that raises an exception
        wrapper_exc = fake_cosmos / "wrapper_exc.py"
        wrapper_exc.write_text("raise RuntimeError('simulated wrapper failure')\n", encoding="utf-8")
        cmd_exc = installed_cmd.replace(
            session._wrapper_path().as_posix(),
            wrapper_exc.as_posix(),
        )
        run_exc = subprocess.run(
            cmd_exc,
            input='{"session_id": "s1", "hook_event_name": "UserPromptSubmit"}',
            shell=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(
            run_exc.returncode,
            0,
            f"Exact installed command must exit 0 when wrapper raises exception, got {run_exc.returncode}",
        )
        payload_exc = json.loads(run_exc.stdout)
        self.assertIn("hookSpecificOutput", payload_exc)
        ctx_exc = payload_exc["hookSpecificOutput"].get("additionalContext", "")
        self.assertNotIn("\n", ctx_exc, "Context must only be a single line")
        self.assertIn("Cosmos continuity unavailable", ctx_exc)
        self.assertIn("RuntimeError", ctx_exc)

    def test_missing_command_does_not_block(self) -> None:
        """When the target command or executable is missing, wrapper exits 0 with a one-line note."""
        nonexistent_script = self.project_path / "does_not_exist_script.py"
        cmd = [
            sys.executable,
            str(WRAPPER_SCRIPT),
            sys.executable,
            str(nonexistent_script),
            "continuity",
            "--root",
            str(self.project_path),
        ]
        run = subprocess.run(
            cmd,
            input='{"hook_event_name": "UserPromptSubmit"}',
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(run.returncode, 0, "Missing command must not exit non-zero")
        payload = json.loads(run.stdout)
        output = payload.get("hookSpecificOutput", {})
        self.assertEqual(output.get("hookEventName"), "UserPromptSubmit")
        context = output.get("additionalContext", "")
        self.assertNotIn("\n", context)
        self.assertIn("Cosmos continuity unavailable", context)

    def test_crashing_script_does_not_block(self) -> None:
        """When the target script throws an exception or exits with code 1, wrapper exits 0."""
        crashing_script = self.project_path / "crash.py"
        crashing_script.write_text(
            "import sys\nsys.stderr.write('Traceback (most recent call last): boom\\n')\nsys.exit(1)\n",
            encoding="utf-8",
        )
        cmd = [
            sys.executable,
            str(WRAPPER_SCRIPT),
            sys.executable,
            str(crashing_script),
        ]
        run = subprocess.run(
            cmd,
            input='{"hook_event_name": "UserPromptSubmit"}',
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(run.returncode, 0, "Crashing script must not block the owner")
        payload = json.loads(run.stdout)
        output = payload.get("hookSpecificOutput", {})
        context = output.get("additionalContext", "")
        self.assertNotIn("\n", context)
        self.assertIn("Cosmos continuity unavailable", context)
        self.assertIn("code 1", context)

    def test_timing_out_script_does_not_block(self) -> None:
        """When the target script hangs, wrapper kills it within timeout and exits 0."""
        hanging_script = self.project_path / "hang.py"
        hanging_script.write_text(
            "import time\ntime.sleep(60)\n",
            encoding="utf-8",
        )
        cmd = [
            sys.executable,
            str(WRAPPER_SCRIPT),
            "--timeout",
            "1.0",
            "--",
            sys.executable,
            str(hanging_script),
        ]
        start_time = time.monotonic()
        run = subprocess.run(
            cmd,
            input='{"hook_event_name": "UserPromptSubmit"}',
            capture_output=True,
            text=True,
            timeout=10,
        )
        duration = time.monotonic() - start_time
        self.assertLess(duration, 5.0, "Wrapper must terminate timed out process promptly")
        self.assertEqual(run.returncode, 0, "Timed out command must not exit non-zero")
        payload = json.loads(run.stdout)
        output = payload.get("hookSpecificOutput", {})
        context = output.get("additionalContext", "")
        self.assertNotIn("\n", context)
        self.assertIn("Cosmos continuity unavailable", context)
        self.assertIn("timed out", context)

    def test_successful_continuity_passthrough(self) -> None:
        """When the target command succeeds, its stdout JSON is emitted and exits 0."""
        good_script = self.project_path / "good.py"
        expected_context = "== Cosmos continuity ==\nWorking tree clean at 1234567\n"
        good_script.write_text(
            "import json\n"
            f"payload = {{'hookSpecificOutput': {{'hookEventName': 'UserPromptSubmit', 'additionalContext': {repr(expected_context)}}}}}\n"
            "print(json.dumps(payload))\n",
            encoding="utf-8",
        )
        cmd = [
            sys.executable,
            str(WRAPPER_SCRIPT),
            sys.executable,
            str(good_script),
        ]
        run = subprocess.run(
            cmd,
            input='{"hook_event_name": "UserPromptSubmit"}',
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(run.returncode, 0)
        payload = json.loads(run.stdout)
        self.assertEqual(
            payload.get("hookSpecificOutput", {}).get("additionalContext"),
            expected_context,
        )

    def test_install_and_uninstall_roundtrip(self) -> None:
        """session.install writes the wrapped continuity hook, and uninstall cleans it up."""
        settings_path = session.install(self.project_path)
        self.assertTrue(settings_path.is_file())
        settings = json.loads(settings_path.read_text(encoding="utf-8"))

        user_hooks = settings.get("hooks", {}).get("UserPromptSubmit", [])
        self.assertTrue(len(user_hooks) >= 1)
        hook_cmd = user_hooks[0]["hooks"][0]["command"]

        # Hook command must invoke cosmos_continuity_wrapper.py via the inline launcher
        self.assertIn("cosmos_continuity_wrapper.py", hook_cmd)
        self.assertIn("cosmos_session_start.py", hook_cmd)
        self.assertIn("continuity", hook_cmd)
        self.assertIn("-I -c", hook_cmd)

        # Executing the installed hook command directly succeeds with exit 0
        run = subprocess.run(
            hook_cmd,
            shell=True,
            input='{"hook_event_name": "UserPromptSubmit"}',
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(run.returncode, 0)
        payload = json.loads(run.stdout)
        self.assertIn("hookSpecificOutput", payload)

        # Uninstall removes it cleanly
        uninstalled = session.uninstall(self.project_path)
        self.assertTrue(uninstalled)
        settings_after = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertNotIn("UserPromptSubmit", settings_after.get("hooks", {}))

    def test_main_never_raises_on_invalid_input(self) -> None:
        """wrapper.main always returns 0 even on empty or malformed argv."""
        with mock.patch.object(sys, "stdin", io.StringIO("")), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(wrapper.main([]), 0)
            self.assertEqual(wrapper.main(["--timeout", "not_a_number"]), 0)

    def test_empty_cmd_skips_read_stdin_bounded_and_handoff_uses_devnull(self) -> None:
        """Empty cmd avoids reading stdin; handoff git status closes child stdin via DEVNULL."""
        with mock.patch.object(wrapper, "read_stdin_bounded", side_effect=AssertionError("must not block on stdin when cmd is empty")), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(wrapper.main([]), 0)

        fake_proc = mock.Mock(stdout="?? tools/cosmos_guard.py\n")
        with mock.patch.object(handoff.subprocess, "run", return_value=fake_proc) as run_mock:
            files = handoff._get_uncommitted_files(self.project_path)
        self.assertEqual(files, ["tools/cosmos_guard.py"])
        self.assertEqual(run_mock.call_args.kwargs.get("stdin"), handoff.subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
