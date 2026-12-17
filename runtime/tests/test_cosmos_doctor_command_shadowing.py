"""Regression guard for the 2026-09-16 command-shadowing incident (program W1a.00, rule R-0).

A stray extensionless markdown file named `powershell` in C:\\Windows\\System32 was
resolved by Git Bash before the real powershell.exe, so every `powershell ...` call
executed the document as a shell script. `cosmos doctor` must detect this class.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_doctor as doctor


class CommandShadowingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-shadow-")
        self.base = Path(self._tmp.name)
        self.early = self.base / "early"
        self.late = self.base / "late"
        self.early.mkdir()
        self.late.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def path_env(self) -> str:
        return os.pathsep.join([str(self.early), str(self.late)])

    def test_text_file_before_real_executable_is_detected(self):
        (self.early / "powershell").write_text("# A markdown document\n\nCosmos owns the world.\n", encoding="utf-8")
        (self.late / "powershell.exe").write_bytes(b"MZ\x90\x00fake-pe")
        result = doctor._check_command_shadowing(self.path_env(), ("powershell",))
        self.assertFalse(result["passed"])
        self.assertEqual(result["shadowed"][0]["path"], str(self.early / "powershell"))

    def test_real_executable_first_passes(self):
        (self.early / "powershell.exe").write_bytes(b"MZ\x90\x00fake-pe")
        (self.late / "powershell").write_text("stray text later on PATH\n", encoding="utf-8")
        result = doctor._check_command_shadowing(self.path_env(), ("powershell",))
        self.assertTrue(result["passed"], result)

    def test_shebang_script_is_executable(self):
        (self.early / "cosmos").write_text("#!/usr/bin/env python\nprint('ok')\n", encoding="utf-8")
        result = doctor._check_command_shadowing(self.path_env(), ("cosmos",))
        self.assertTrue(result["passed"], result)

    def test_missing_command_is_not_a_shadowing_failure(self):
        result = doctor._check_command_shadowing(self.path_env(), ("definitely-not-installed",))
        self.assertTrue(result["passed"])

    def test_doctor_includes_the_check(self):
        report = doctor.run_doctor(self.base, no_gates=True)
        self.assertIn("command-shadowing", [c["check"] for c in report["checks"]])


if __name__ == "__main__":
    unittest.main()
