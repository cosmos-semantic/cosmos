"""Popup check (owner directive, 2026-10-11: Cosmos must never take the screen from the user).

Launches what the owner would see, and watches the screen while it runs:
  1. the exact SessionStart hook command (`pythonw.exe -m tools.cosmos_watchdog ensure`), launched the way an app
     launches a hook: from a parent with no console (CreateProcessW with DETACHED_PROCESS, not through the launcher);
  2. the gate service (`serve`, one round, empty PR list, local forge);
  3. a PowerShell stand-in for a demo, with console children (powershell, cmd, git) under it.

Every visible top-level window that appears during the run and belongs to one of those processes, or to any console
host (conhost.exe, a ConsoleWindowClass window), is a popup. Any popup fails the check. The check uses its own temporary
homes and ports, and stops only the processes it started (by pid). Windows only; elsewhere it reports "skipped".

Run: python -m tools.cosmos_popup_check [--report FILE]     exit 0 = no popup, 1 = popup, 2 = error
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from tools import cosmos_proc as proc

PORT = 47917  # the check's own daemon port (the owner's watchdog port is never used)
CONSOLE_HOSTS = {"conhost.exe", "openconsole.exe", "windowsterminal.exe"}
CONSOLE_CLASSES = {"ConsoleWindowClass"}
SAMPLE_EVERY_S = 0.25
MAX_RUN_S = 90.0
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def _windows_api():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc_type, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    return user32, proc_type


def visible_windows() -> dict[int, dict[str, Any]]:
    """Every visible top-level window: handle -> owner pid, class and title (Win32 EnumWindows, no process started)."""
    import ctypes
    from ctypes import wintypes
    user32, proc_type = _windows_api()
    found: dict[int, dict[str, Any]] = {}

    def visit(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            cls = ctypes.create_unicode_buffer(256)
            title = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            user32.GetWindowTextW(hwnd, title, 256)
            found[int(hwnd)] = {"pid": int(owner.value), "class": cls.value, "title": title.value}
        return True

    user32.EnumWindows(proc_type(visit), 0)
    return found


def launch_from_no_console_parent(command_line: str, cwd: str, timeout_s: float = 120.0) -> tuple[int, int]:
    """Run a command line the way an app launches a hook: the child is created DETACHED (no console), so it has no console
    to inherit. Returns (pid, exit code). Win32 CreateProcessW through ctypes; the caller's environment is inherited."""
    import ctypes
    from ctypes import wintypes

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
                    ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                    ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                        ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
    info = STARTUPINFOW()
    info.cb = ctypes.sizeof(STARTUPINFOW)
    pi = PROCESS_INFORMATION()
    buffer = ctypes.create_unicode_buffer(command_line)
    ok = kernel32.CreateProcessW(None, buffer, None, None, False, DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                                 None, cwd, ctypes.byref(info), ctypes.byref(pi))
    if not ok:
        raise OSError(ctypes.get_last_error(), "CreateProcessW failed for the hook command")
    try:
        kernel32.WaitForSingleObject(pi.hProcess, int(timeout_s * 1000))
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        return int(pi.dwProcessId), int(code.value)
    finally:
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(pi.hProcess)


def hook_command(port: int) -> str:
    """The exact SessionStart command Claude Code runs (from the setup module, so the check tests what is installed)."""
    from tools import cosmos_setup
    entries = cosmos_setup._watchdog_entries(sys.executable, port)
    return entries["SessionStart"][0]["hooks"][0]["command"]


def classify_new_windows(before: dict[int, dict[str, Any]], now: dict[int, dict[str, Any]], names: dict[int, str],
                         tree: set[int], seen: set[int]) -> list[dict[str, Any]]:
    """The popups among the windows that appeared since ``before``: owned by a process of the check's tree, or by a
    console host. Pure (no Win32 calls), so the rule is tested without opening any window. ``seen`` is updated."""
    popups: list[dict[str, Any]] = []
    for handle, info in now.items():
        if handle in before or handle in seen:
            continue
        seen.add(handle)
        owner_name = names.get(info["pid"], "").lower()
        from_tree = info["pid"] in tree
        console = owner_name in CONSOLE_HOSTS or info["class"] in CONSOLE_CLASSES
        if from_tree or console:
            popups.append({"handle": handle, "pid": info["pid"], "process": owner_name, "class": info["class"],
                           "title": info["title"], "from_check_tree": from_tree})
    return popups


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.cosmos_popup_check")
    parser.add_argument("--report", type=Path, default=None, help="also write the result as JSON to this file")
    args = parser.parse_args(argv)
    if os.name != "nt":
        result = {"status": "skipped", "reason": "the popup check is Windows-only"}
        print(json.dumps(result, indent=1))
        return 0

    work = Path(tempfile.mkdtemp(prefix="cosmos-popup-check-"))
    repo_root = str(Path(__file__).resolve().parents[1])
    env = dict(os.environ, COSMOS_WATCHDOG_HOME=str(work / "watchdog"), COSMOS_WATCHDOG_PORT=str(PORT),
               COSMOS_GATE_HOME=str(work / "gate"), COSMOS_GATE_STARTUP_DIR=str(work / "startup"))
    env.pop("CLAUDECODE", None)
    saved_env = {key: os.environ.get(key) for key in ("COSMOS_WATCHDOG_HOME", "COSMOS_WATCHDOG_PORT", "COSMOS_GATE_HOME",
                                                       "COSMOS_GATE_STARTUP_DIR")}
    os.environ.update({key: env[key] for key in saved_env})  # the hook launch inherits the check's environment
    started: list[int] = []  # every pid this check starts (stopped at the end, by pid)
    tree: set[int] = set()
    try:
        before = visible_windows()
        python = sys.executable

        # 1. the SessionStart hook command, from a parent with no console (the way an app launches it)
        hook_pid, hook_exit = launch_from_no_console_parent(hook_command(PORT), cwd=repo_root)
        started.append(hook_pid)
        tree.add(hook_pid)
        daemon_record = work / "watchdog" / "daemon.json"
        for _ in range(60):
            if daemon_record.is_file():
                break
            time.sleep(0.25)
        if daemon_record.is_file():
            daemon_pid = int(json.loads(daemon_record.read_text(encoding="utf-8")).get("pid") or 0)
            if daemon_pid:
                started.append(daemon_pid)
                tree.add(daemon_pid)

        # 2. the installed logon launcher, run the way Windows runs it at logon: `cosmos setup` writes it into a temporary
        #    Startup folder, then wscript starts it from a parent with no console. It starts the gate service, which runs one
        #    round over an empty PR list (local forge, no network) and records its pid. The check passes only if the
        #    launcher itself started the service, so the logon path is what is tested.
        from tools import cosmos_gate_service
        (work / "gate").mkdir(parents=True, exist_ok=True)
        records = work / "forge.json"
        records.write_text(json.dumps({"owner": "popup-check", "prs": [], "statuses": {}, "comments": [], "merged": []}),
                           encoding="utf-8")
        local_args = ["-m", "tools.cosmos_gate", "serve", "--forge", "local", "--origin", str(work / "origin.git"),
                      "--records", str(records), "--max-rounds", "1", "--interval-seconds", "1"]
        installed = cosmos_gate_service.install(python, start=False, serve_args=local_args,
                                                   code_root=Path(repo_root))  # the test runs this checkout
        launcher_pid, launcher_exit = launch_from_no_console_parent(
            f'wscript.exe //B //Nologo "{installed["path"]}"', cwd=repo_root)
        started.append(launcher_pid)
        service_record = work / "gate" / cosmos_gate_service.PID_FILE
        for _ in range(240):  # the service claims its pid when it starts
            if service_record.is_file():
                break
            time.sleep(0.25)
        if not service_record.is_file():
            raise RuntimeError("the installed logon launcher did not start the gate service within 60 s")
        gate_pid = int(json.loads(service_record.read_text(encoding="utf-8"))["pid"])
        started.append(gate_pid)
        tree.add(gate_pid)

        # 3. a demo stand-in: PowerShell with console children (powershell, cmd, git) under it
        demo = proc.Popen(["powershell.exe", "-NoProfile", "-Command",
                           "& git --version; & cmd.exe /c echo popup-check; Start-Sleep -Milliseconds 500"],
                          env=env, stdin=proc.DEVNULL, stdout=proc.PIPE, stderr=proc.STDOUT, text=True)
        started.append(demo.pid)
        tree.add(demo.pid)

        # sample the screen while the launched processes run
        popups: list[dict[str, Any]] = []
        seen_windows: set[int] = set()
        deadline = time.time() + MAX_RUN_S
        finished = False
        while time.time() < deadline:
            table = proc.process_table()
            names = {row["pid"]: row["name"] for row in table}
            for row in table:
                if row["ppid"] in tree:
                    tree.add(row["pid"])
            popups.extend(classify_new_windows(before, visible_windows(), names, tree, seen_windows))
            if demo.poll() is not None and (work / "gate" / "serve-status.json").is_file():  # the service's round is done
                finished = True
                time.sleep(SAMPLE_EVERY_S)  # one more sample: a window opened just before the processes exited
                popups.extend(classify_new_windows(before, visible_windows(), names, tree, seen_windows))
                break
            time.sleep(SAMPLE_EVERY_S)

        result = {"status": "pass" if not popups else "fail", "new_visible_windows_from_cosmos": len(popups),
                  "popups": popups, "tree_size": len(tree),
                  "launched": {"hook": hook_pid, "logon_launcher": launcher_pid, "gate": gate_pid, "demo": demo.pid},
                  "logon_launcher": {"path": installed["path"], "exit_code": launcher_exit, "service_pid": gate_pid},
                  "hook_command": hook_command(PORT), "hook_exit_code": hook_exit, "finished": finished}
    except Exception as exc:  # noqa: BLE001 - the check reports its own failure rather than hiding it
        result = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}", "popups": [],
                  "launched": started}
    finally:
        for pid in started:
            try:
                proc.kill_tree(pid)
            except Exception:  # noqa: BLE001
                pass
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(work, ignore_errors=True)

    text = json.dumps(result, indent=1)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8")
    return {"pass": 0, "fail": 1}.get(result["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
