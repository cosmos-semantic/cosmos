"""Static guard (owner directive, 2026-10-11: never take the screen from the user).

Every process start in tools/ and runtime/ goes through tools/cosmos_proc, which gives every Windows launch
CREATE_NO_WINDOW and strips DETACHED_PROCESS and CREATE_NEW_CONSOLE. This test fails on any bypass: a raw
``import subprocess``, os.system or os.popen calls, a launch that asks for a detached process or a new console, a
JS spawn without windowsHide, or a PowerShell Start-Process without a hidden window. The runtime half of the guard
is the popup check (tools/cosmos_popup_check.py).
"""
from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]

# The launcher itself is the only module allowed to name the process primitives directly.
PROCESS_START_EXEMPT = {"tools/cosmos_proc.py"}
# The containment test passes a detached flag IN as input to prove the policy overrides it (a test input, not a launch).
DETACHED_TEST_INPUT_EXEMPT = {"runtime/tests/test_w304_silent_background.py"}

RAW_PYTHON = [
    (re.compile(r"^[ \t]*import subprocess[ \t]*\r?$", re.MULTILINE),
     "import subprocess: use `from tools import cosmos_proc as subprocess`"),
    (re.compile(r"^[ \t]*from subprocess import", re.MULTILINE),
     "from subprocess import: route through tools/cosmos_proc"),
    # os.system called as code (a quoted name in a test table is not a call)
    (re.compile(r"(?<![\"'])\bos\.system\("), "os.system: route through tools/cosmos_proc"),
    (re.compile(r"(?<![\"'])\bos\.popen\("), "os.popen: route through tools/cosmos_proc"),
]

# A launch that asks for a detached process or a new console: a flags value assigned to a process start. Constants
# that name the flags, and tests that assert them, are not launches and are not flagged (the launcher strips them).
DETACHED_LAUNCH = re.compile(r"(creationflags\s*=|\bflags\s*(?:=|\|=))[^#\n]*\bDETACHED_PROCESS\b")
NEW_CONSOLE_LAUNCH = re.compile(r"(creationflags\s*=|\bflags\s*(?:=|\|=))[^#\n]*\bCREATE_NEW_CONSOLE\b")

SPAWN_IN_JS = re.compile(r"\b(spawn|spawnSync|exec|execSync|execFile|execFileSync|fork)\(")
START_PROCESS = re.compile(r"Start-Process\b")


def _files(base: str, suffix: str) -> list[pathlib.Path]:
    return sorted(p for p in (ROOT / base).rglob(f"*{suffix}") if "__pycache__" not in p.parts)


def _rel(path: pathlib.Path) -> str:
    return path.relative_to(ROOT).as_posix()


class NoRawProcessStartTests(unittest.TestCase):
    def test_python_in_tools_and_runtime_starts_processes_only_through_the_launcher(self):
        bad: list[str] = []
        for base in ("tools", "runtime"):
            for path in _files(base, ".py"):
                rel = _rel(path)
                if rel in PROCESS_START_EXEMPT:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                checks = [(pattern, label) for pattern, label in RAW_PYTHON]
                if rel not in DETACHED_TEST_INPUT_EXEMPT:
                    checks += [(DETACHED_LAUNCH, "a detached launch: a detached process has no console; use the launcher"),
                               (NEW_CONSOLE_LAUNCH, "a launch asking for a new console window")]
                for pattern, label in checks:
                    for match in pattern.finditer(text):
                        line = text.count("\n", 0, match.start()) + 1
                        bad.append(f"{rel}:{line}: {label}")
        self.assertEqual(bad, [], "process starts that bypass tools/cosmos_proc:\n" + "\n".join(bad[:60]))

    def test_js_spawns_in_tools_hide_their_window(self):
        bad: list[str] = []
        for path in _files("tools", ".js"):
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            for index, line in enumerate(lines):
                if SPAWN_IN_JS.search(line) and "child_process" not in line:
                    window = "\n".join(lines[index:index + 12])
                    if "windowsHide: true" not in window:
                        bad.append(f"{_rel(path)}:{index + 1}: spawn without windowsHide: true")
                if "detached: true" in line:
                    bad.append(f"{_rel(path)}:{index + 1}: detached: true (on Windows this is DETACHED_PROCESS)")
        self.assertEqual(bad, [], "JS process starts that can open a window:\n" + "\n".join(bad))

    def test_powershell_in_the_repo_never_starts_a_visible_process(self):
        bad: list[str] = []
        for base in ("tools", "scripts"):
            for path in _files(base, ".ps1"):
                for index, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines()):
                    if START_PROCESS.search(line) and "-WindowStyle Hidden" not in line:
                        bad.append(f"{_rel(path)}:{index + 1}: Start-Process without -WindowStyle Hidden")
        self.assertEqual(bad, [], "PowerShell process starts that can open a window:\n" + "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
