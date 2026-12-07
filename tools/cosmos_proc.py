"""The one process launcher for Cosmos (owner directive, 2026-10-11: never take the screen from the user).

Why this exists: on Windows, a process with NO console that starts a console program makes Windows create a NEW
visible window. A detached background daemon therefore popped a window for every console child (powershell, cmd,
git, claude). The fix is in the design, not in each call:

* Every subprocess start in tools/ and runtime/ goes through this module. ``import subprocess`` is replaced by
  ``from tools import cosmos_proc as subprocess``, so every existing call routes here. The static test
  runtime/tests/test_cosmos_no_raw_process_start.py fails if any file imports subprocess directly.
* On Windows every launch gets CREATE_NO_WINDOW and a hidden STARTUPINFO. DETACHED_PROCESS and CREATE_NEW_CONSOLE are
  removed: a detached process has no console, and every console child of it would open a window.
* Background services start through ``start_daemon``: python.exe with CREATE_NO_WINDOW (never pythonw alone, never
  DETACHED_PROCESS). Their children inherit the hidden console.
* Liveness and kill are in-process Win32 calls (OpenProcess, TerminateProcess, Toolhelp snapshots), not tasklist or
  taskkill, so polling a daemon starts no process at all.
"""
from __future__ import annotations

import os
import signal
import subprocess as _sp
import sys
import time
from typing import Any, Optional

PIPE = _sp.PIPE
DEVNULL = _sp.DEVNULL
STDOUT = _sp.STDOUT
CalledProcessError = _sp.CalledProcessError
TimeoutExpired = _sp.TimeoutExpired
CompletedProcess = _sp.CompletedProcess

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
DETACHED_PROCESS = 0x00000008  # never used by Cosmos: stripped from every launch
CREATE_NEW_CONSOLE = 0x00000010  # never used by Cosmos: stripped from every launch
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0

_FORBIDDEN_FLAGS = DETACHED_PROCESS | CREATE_NEW_CONSOLE


def _hidden(kwargs: dict[str, Any]) -> dict[str, Any]:
    """The launch options that keep the process from taking the screen (Windows only; a no-op elsewhere)."""
    if os.name != "nt":
        return kwargs
    flags = int(kwargs.get("creationflags") or 0)
    kwargs["creationflags"] = (flags & ~_FORBIDDEN_FLAGS) | CREATE_NO_WINDOW
    if kwargs.get("startupinfo") is None:
        info = _sp.STARTUPINFO()
        info.dwFlags |= STARTF_USESHOWWINDOW
        info.wShowWindow = SW_HIDE
        kwargs["startupinfo"] = info
    return kwargs


class Popen(_sp.Popen):
    """subprocess.Popen with the hidden launch options applied."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **_hidden(kwargs))


def run(*args: Any, stop_owned_tree_on_timeout: bool = False, **kwargs: Any) -> _sp.CompletedProcess:
    """subprocess.run with the hidden launch options applied.

    ``stop_owned_tree_on_timeout`` (opt-in, consumed here and never passed to subprocess): when the timeout expires, the
    process and every process it started are stopped and awaited (bounded), not the parent alone, and TimeoutExpired is
    raised with the output collected so far. See ``_run_owning_tree``."""
    if not stop_owned_tree_on_timeout:
        return _sp.run(*args, **_hidden(kwargs))
    return _run_owning_tree(*args, **kwargs)


def check_output(*args: Any, **kwargs: Any) -> Any:
    return _sp.check_output(*args, **_hidden(kwargs))


def call(*args: Any, **kwargs: Any) -> int:
    return _sp.call(*args, **_hidden(kwargs))


def check_call(*args: Any, **kwargs: Any) -> int:
    return _sp.check_call(*args, **_hidden(kwargs))


def __getattr__(name: str) -> Any:  # every other subprocess name (SubprocessError, list2cmdline, ...) passes through
    return getattr(_sp, name)


# --- background services ---------------------------------------------------------------------------------------------

def start_daemon(argv: list[str], *, cwd: Optional[str] = None, env: Optional[dict[str, str]] = None,
                 log: Optional[str] = None) -> "Popen":
    """Start a background service: python.exe with CREATE_NO_WINDOW, its own process group, no detach.

    Its console children inherit the hidden console, so nothing they start can open a window. Output goes to ``log``
    (appended) or is discarded. The caller records the pid (liveness is checked with ``is_alive``)."""
    out: Any = DEVNULL
    handle = None
    if log:
        os.makedirs(os.path.dirname(log) or ".", exist_ok=True)
        handle = open(log, "a", encoding="utf-8")
        out = handle
    try:
        flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        kwargs: dict[str, Any] = {"cwd": cwd, "env": env, "stdin": DEVNULL, "stdout": out, "stderr": STDOUT,
                                  "close_fds": True, "creationflags": flags}
        if os.name == "nt":
            kwargs["startupinfo"] = None  # filled in by _hidden
        proc = Popen(argv, **kwargs)
    finally:
        if handle is not None:
            handle.close()
    return proc


# --- in-process process inspection (no tasklist, no taskkill) -----------------------------------------------------------

def is_alive(pid: int) -> bool:
    """True when the process exists and has not exited. Win32: OpenProcess + GetExitCodeProcess (no process started)."""
    if not pid or pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        # kill(pid, 0) also succeeds for a zombie, which has exited and only awaits reaping (a container's PID 1 may
        # never reap it). With a /proc table its state decides; without one, existence is all there is.
        if not os.path.isdir(_PROC_ROOT):
            return True
        try:
            state, _group = _proc_stat(str(pid))
        except FileNotFoundError:
            return False  # reaped between the probe and the read
        except (OSError, IndexError, ValueError):
            return True  # unknown is not exited
        return state not in ("Z", "X")
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def process_table() -> list[dict[str, Any]]:
    """Every process: pid, parent pid, executable name. Win32 Toolhelp snapshot (no process started)."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return []
    rows: list[dict[str, Any]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            rows.append({"pid": entry.th32ProcessID, "ppid": entry.th32ParentProcessID, "name": entry.szExeFile})
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return rows


def descendants(pid: int) -> list[int]:
    """The pid's child processes, grandchildren and so on (from the process table)."""
    children: dict[int, list[int]] = {}
    for row in process_table():
        children.setdefault(row["ppid"], []).append(row["pid"])
    out: list[int] = []
    stack = [pid]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in out and child != pid:
                out.append(child)
                stack.append(child)
    return out


def _terminate(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, signal.SIGTERM)
            return True
        except OSError:
            return False
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def kill_tree(pid: int) -> int:
    """Stop a process and its descendants, children first. Returns how many were stopped (no process started)."""
    targets = list(reversed(descendants(pid))) + [pid]  # children first
    stopped = 0
    for target in targets:
        if _terminate(target):
            stopped += 1
    return stopped


# --- an unattended command and everything it starts, contained (Windows Job Object) -----------------------------------------

CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_EXTENDED_LIMIT_INFORMATION = 9  # JobObjectExtendedLimitInformation
_JOB_BASIC_ACCOUNTING_INFORMATION = 1  # JobObjectBasicAccountingInformation
TIMED_OUT = 124  # the exit code of a command stopped by its time limit (as timeout(1) does)


class JobObject:
    """A Windows Job Object: the process-group limit the OS itself enforces on a command and every process it starts.

    * KILL_ON_JOB_CLOSE: when this object (or the process holding it) goes away, the whole tree dies with it, so an agent
      that outlives its supervisor cannot keep working;
    * ACTIVE_PROCESS limit: the tree can never have more than N processes alive at once (a runaway fork stops at N);
    * ``terminate`` stops every process in the job at once, ``accounting`` counts them (kernel accounting, no process started).

    Standard library only (ctypes over kernel32), the same route as is_alive and kill_tree above."""

    def __init__(self, max_processes: Optional[int] = None) -> None:
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        self._kernel32 = kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                                                      ctypes.POINTER(wintypes.DWORD)]
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes",
                                                                "OtherBytes")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        class ACCOUNTING(ctypes.Structure):
            _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                        ("ThisPeriodTotalUserTime", ctypes.c_longlong), ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                        ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                        ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

        self._accounting_type = ACCOUNTING
        self._handle = kernel32.CreateJobObjectW(None, None)
        if not self._handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        info = EXTENDED()
        info.Basic.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if max_processes:
            info.Basic.LimitFlags |= JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            info.Basic.ActiveProcessLimit = int(max_processes)
        if not kernel32.SetInformationJobObject(self._handle, _JOB_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info),
                                                ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "SetInformationJobObject failed")

    def assign(self, process_handle: int) -> None:
        if not self._kernel32.AssignProcessToJobObject(self._handle, int(process_handle)):
            raise OSError(self._ctypes.get_last_error(), "AssignProcessToJobObject failed")

    def accounting(self) -> dict[str, int]:
        from ctypes import wintypes
        info = self._accounting_type()
        got = wintypes.DWORD()
        if not self._kernel32.QueryInformationJobObject(self._handle, _JOB_BASIC_ACCOUNTING_INFORMATION, self._ctypes.byref(info),
                                                         self._ctypes.sizeof(info), self._ctypes.byref(got)):
            raise OSError(self._ctypes.get_last_error(), "QueryInformationJobObject failed")
        return {"active": int(info.ActiveProcesses), "total": int(info.TotalProcesses)}

    def active(self) -> int:
        return self.accounting()["active"]

    def terminate(self, exit_code: int = 1) -> None:
        self._kernel32.TerminateJobObject(self._handle, exit_code)

    def close(self) -> None:
        if getattr(self, "_handle", None):
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


def run_contained(argv: list[str], *, max_seconds: Optional[float] = None, max_processes: Optional[int] = None,
                  cwd: Optional[str] = None, env: Optional[dict[str, str]] = None, **popen_kwargs: Any) -> dict[str, Any]:
    """Run a command (an unattended agent) so that it and everything it starts stop together.

    The command runs inside a Job Object (Windows; it starts suspended, joins the job, then runs, so it cannot start a child
    before the limits apply). It is stopped with its whole tree when ``max_seconds`` of wall-clock time pass (exit code 124),
    it can never have more than ``max_processes`` processes alive, and processes it leaves running when it exits are stopped
    too. Elsewhere the same time limit and tree cleanup use a process group; the process-count limit is not enforced there
    and the result says so. Returns {returncode, timed_out, leftover_stopped, peak_processes, enforced}."""
    import time
    if os.name != "nt":
        proc = Popen(argv, cwd=cwd, env=env, start_new_session=True, **popen_kwargs)
        timed_out = False
        try:
            proc.wait(timeout=max_seconds)
        except TimeoutExpired:
            timed_out = True
        leftover = 0
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            leftover = 1
        except OSError:
            pass
        proc.wait()
        return {"returncode": TIMED_OUT if timed_out else proc.returncode, "timed_out": timed_out, "leftover_stopped": leftover,
                "peak_processes": None, "enforced": ["time-limit", "process-group-cleanup"]}
    import ctypes
    job = JobObject(max_processes)
    enforced = ["kill-on-close"] + (["active-process-limit"] if max_processes else []) + (["time-limit"] if max_seconds else [])
    flags = int(popen_kwargs.pop("creationflags", 0)) | CREATE_SUSPENDED
    proc = Popen(argv, cwd=cwd, env=env, creationflags=flags, **popen_kwargs)
    try:
        job.assign(int(proc._handle))
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess(ctypes.c_void_p(int(proc._handle)))
    except BaseException:
        _terminate(proc.pid)
        job.close()
        raise
    peak = 1
    timed_out = False
    leftover = 0
    deadline = time.time() + max_seconds if max_seconds else None
    try:
        while proc.poll() is None:
            peak = max(peak, job.active())
            if deadline is not None and time.time() >= deadline:
                timed_out = True
                break
            time.sleep(0.05)
        peak = max(peak, job.active())
        leftover = job.active() - (1 if proc.poll() is None else 0)  # processes still running besides the command itself
        job.terminate(TIMED_OUT if timed_out else 0)  # the command's whole tree, whatever is still running
        proc.wait()
    finally:
        job.close()
    return {"returncode": TIMED_OUT if timed_out else proc.returncode, "timed_out": timed_out, "leftover_stopped": max(0, leftover),
            "peak_processes": peak, "enforced": enforced}
# --- run(..., stop_owned_tree_on_timeout=True) --------------------------------------------------------------------------

OWNED_TREE_GRACE_S = 10.0  # the bound on stopping, awaiting and draining an owned tree after its timeout


class _OwnedTree:
    """The processes one launch owns: the parent and everything it starts, and nothing else.

    Windows: the parent starts suspended, joins a job object of its own and is then resumed, so every process it starts
    is in the job from its first instruction; stopping the tree is TerminateJobObject, and the job's active-process count
    says when it is gone. (No kill-on-close: a run that finishes in time leaves its descendants exactly as before.) If the
    job cannot be made, the descendants found from the process table are the tree instead. Elsewhere: the parent leads a
    new session, and the tree is its process group."""

    def __init__(self) -> None:
        self.job: Optional[int] = None
        self.pids: list[int] = []

    def launch_options(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        if os.name == "nt":
            self.job = _job_create()
            if self.job is not None:
                kwargs["creationflags"] = int(kwargs.get("creationflags") or 0) | CREATE_SUSPENDED
        else:
            kwargs.setdefault("start_new_session", True)
        return kwargs

    def started(self, process: "Popen") -> None:
        if self.job is None:
            return
        joined = _job_assign(self.job, int(process._handle))  # type: ignore[attr-defined]
        if not _resume(process.pid):
            process.kill()
            self.close()
            raise OSError(f"the process {process.pid} could not be resumed after it was started suspended")
        if not joined:
            self.close()  # the descendants found from the process table are the tree instead

    def stop(self, process: "Popen", deadline: float) -> bool:
        """Stop the parent and its descendants and await them until ``deadline``. True when none is left running."""
        if self.job is not None:
            _job_terminate(self.job)
            while _job_active(self.job) and time.monotonic() < deadline:
                time.sleep(0.05)
            return not _job_active(self.job) and _waited(process, deadline)
        if os.name != "nt":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            # A member that has exited stays in the group as a zombie until something reaps it (a container's PID 1 may
            # never do so): only a member that still runs keeps the tree unstopped. Once the parent is reaped, wait()
            # returns at once, so the loop sleeps instead of spinning on it.
            while _group_running(process.pid) and time.monotonic() < deadline:
                if process.poll() is None:
                    _waited(process, min(deadline, time.monotonic() + 0.05))
                else:
                    time.sleep(0.05)
            return _waited(process, deadline) and not _group_running(process.pid)
        self.pids = descendants(process.pid)
        process.kill()
        for pid in reversed(self.pids):
            _terminate(pid)
        while any(is_alive(pid) for pid in self.pids) and time.monotonic() < deadline:
            time.sleep(0.05)
        return _waited(process, deadline) and not any(is_alive(pid) for pid in self.pids)

    def close(self) -> None:
        if self.job is not None:
            _close_handle(self.job)
            self.job = None


def _run_owning_tree(*popenargs: Any, input: Any = None, capture_output: bool = False, timeout: Optional[float] = None,
                     check: bool = False, **kwargs: Any) -> _sp.CompletedProcess:
    """subprocess.run, except that a timeout stops the whole owned tree (``_OwnedTree``) before TimeoutExpired is raised.

    The rest is subprocess.run's contract: input, capture_output, check, the CompletedProcess, and a TimeoutExpired that
    carries the command, the timeout and the output collected so far (``stdout``/``stderr``). The exception also says
    whether the tree was gone within the bound (``owned_tree_stopped``)."""
    if input is not None:
        if kwargs.get("stdin") is not None:
            raise ValueError("stdin and input arguments may not both be used.")
        kwargs["stdin"] = PIPE
    if capture_output:
        if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
            raise ValueError("stdout and stderr arguments may not be used with capture_output.")
        kwargs["stdout"] = PIPE
        kwargs["stderr"] = PIPE
    tree = _OwnedTree()
    try:
        process = Popen(*popenargs, **tree.launch_options(kwargs))
        try:
            tree.started(process)
            stdout, stderr = process.communicate(input, timeout=timeout)
        except _sp.TimeoutExpired as exc:
            deadline = time.monotonic() + OWNED_TREE_GRACE_S
            exc.owned_tree_stopped = tree.stop(process, deadline)  # type: ignore[attr-defined]
            try:  # every writer is gone, so the pipes close and what was said so far can be read (bounded)
                exc.stdout, exc.stderr = process.communicate(timeout=max(0.1, deadline - time.monotonic()))
            except _sp.TimeoutExpired:
                pass  # a writer outside the tree holds a pipe: the output stays what the first wait collected
            raise
        except BaseException:
            process.kill()
            raise
        retcode = process.poll()
        if retcode is None:
            retcode = process.wait()
    finally:
        tree.close()
    if check and retcode:
        raise CalledProcessError(retcode, process.args, output=stdout, stderr=stderr)
    return _sp.CompletedProcess(process.args, retcode, stdout, stderr)


def _waited(process: "Popen", deadline: float) -> bool:
    try:
        process.wait(timeout=max(0.0, deadline - time.monotonic()))
        return True
    except _sp.TimeoutExpired:
        return False


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except OSError:
        return False


_PROC_ROOT = "/proc"


def _proc_stat(entry: str) -> tuple[str, int]:
    """(state, process group) from /proc/<entry>/stat. FileNotFoundError when the process is gone."""
    with open(os.path.join(_PROC_ROOT, entry, "stat"), encoding="utf-8", errors="replace") as handle:
        fields = handle.read().rsplit(")", 1)[1].split()  # the command name may hold spaces and parentheses
    return fields[0], int(fields[2])


def _group_running(pgid: int) -> bool:
    """Whether a member of the process group still runs. With a /proc table, every process whose group is ``pgid`` is
    read and a zombie (Z) or dead (X) one does not count: it has stopped and only awaits reaping. A member whose stat
    cannot be read is counted as running (unknown is not stopped). Without /proc, the group's existence is all there is."""
    try:
        entries = os.listdir(_PROC_ROOT)
    except OSError:
        return _group_alive(pgid)
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            state, group = _proc_stat(entry)
        except FileNotFoundError:
            continue  # it exited and was reaped while the table was read
        except (OSError, IndexError, ValueError):
            return True
        if group == pgid and state not in ("Z", "X"):
            return True
    return False


def _kernel32() -> Any:
    import ctypes
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _job_create() -> Optional[int]:
    import ctypes
    from ctypes import wintypes
    kernel32 = _kernel32()
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    return kernel32.CreateJobObjectW(None, None) or None


def _job_assign(job: int, process_handle: int) -> bool:
    from ctypes import wintypes
    kernel32 = _kernel32()
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    return bool(kernel32.AssignProcessToJobObject(job, process_handle))


def _job_terminate(job: int) -> bool:
    from ctypes import wintypes
    kernel32 = _kernel32()
    kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    return bool(kernel32.TerminateJobObject(job, 1))


def _job_active(job: int) -> int:
    """How many processes in the job are still running (JobObjectBasicAccountingInformation)."""
    import ctypes
    from ctypes import wintypes

    class BASIC_ACCOUNTING(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

    kernel32 = _kernel32()
    kernel32.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                   ctypes.c_void_p)
    info = BASIC_ACCOUNTING()
    if not kernel32.QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None):
        return 1  # unknown is not gone
    return int(info.ActiveProcesses)


def _resume(pid: int) -> bool:
    """Resume the threads of a process that was started suspended (Toolhelp thread snapshot; no process started)."""
    import ctypes
    from ctypes import wintypes

    class THREADENTRY32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
                    ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", ctypes.c_long),
                    ("tpDeltaPri", ctypes.c_long), ("dwFlags", wintypes.DWORD)]

    kernel32 = _kernel32()
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel32.ResumeThread.restype = wintypes.DWORD
    snapshot = kernel32.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return False
    resumed = False
    try:
        entry = THREADENTRY32()
        entry.dwSize = ctypes.sizeof(THREADENTRY32)
        ok = kernel32.Thread32First(snapshot, ctypes.byref(entry))
        while ok:
            if entry.th32OwnerProcessID == pid:
                thread = kernel32.OpenThread(0x0002, False, entry.th32ThreadID)  # THREAD_SUSPEND_RESUME
                if thread:
                    try:
                        resumed = kernel32.ResumeThread(thread) != 0xFFFFFFFF or resumed
                    finally:
                        _close_handle(thread)
            ok = kernel32.Thread32Next(snapshot, ctypes.byref(entry))
    finally:
        _close_handle(snapshot)
    return resumed


def _close_handle(handle: int) -> None:
    from ctypes import wintypes
    kernel32 = _kernel32()
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle(handle)
