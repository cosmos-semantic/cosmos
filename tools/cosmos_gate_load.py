"""What a failed check shows, and what the machine is doing while a timing-sensitive check runs (X-018, X-020).

X-018: a failed check's evidence shows the failing line. A check's output ends with git's line-ending warnings on a Windows
checkout ("warning: in the working copy of ..., CRLF will be replaced by LF"), which pushed the failing assertion out of the
short tail the evidence keeps. ``failure_tail`` drops those warnings and puts the FAIL, assert and Traceback lines first.

X-020: a timing-sensitive check (the watchdog's per-call latency, the speed limits) measures a bound in milliseconds, so it
fails on a machine that is busy with the owner's other work, and the evidence then read as a code failure. The gate waits for
a quiet machine before such a check, and names the outside processes it waited for. Outside means: not the gate's own
process tree. The load is measured with the primitives the project already has and no new dependency: tools/cosmos_proc
(the process table, in-process Win32) and tools/cosmos_check_runner (a process's cumulative CPU seconds; /proc on POSIX).

The gate can run its heavy jobs at below-normal priority (``lower_priority``, switched on with COSMOS_GATE_PRIORITY=below_normal),
so the checks it starts yield the CPU to the owner's interactive work. It is off by default: measured on a machine shared with
other gate runs, a below-normal self-check took 5 to 15 times longer per demo and ran out of its time budget (157 minutes
against 5400 s), so a default of low priority would turn load into timeouts.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Callable, Optional

from tools import cosmos_proc

# --- X-018: the failing line --------------------------------------------------------------------------------------------

# git's own line-ending notices (Windows autocrlf): never the reason a check failed
_GIT_NOISE = re.compile(r"^(warning: (in the working copy of|(LF|CRLF) will be replaced)|The file will have its original line endings)")
_KEY_LINE = re.compile(r"(^FAIL\b|^ERROR\b|\bAssertionError\b|Traceback \(most recent call last\)|^\s*assert\b|"
                       r"^FAILED\b|^\w*(Error|Exception)\b|\bTimeoutExpired\b)")
TAIL_CHARS = 1200  # what the evidence keeps of a failed check (the pass tail stays 400)


def strip_noise(output: str) -> list[str]:
    return [line for line in (output or "").replace("\r\n", "\n").split("\n") if not _GIT_NOISE.match(line.strip())]


def failure_tail(output: str, limit: int = TAIL_CHARS) -> str:
    """The part of a failed check's output the evidence shows: its failing lines first (FAIL, ERROR, AssertionError,
    Traceback, assert), each with the two lines after it, then the end of the output, git's line-ending warnings removed.
    Never longer than ``limit`` characters."""
    lines = strip_noise(output)
    keep: list[int] = []
    for index, line in enumerate(lines):
        if _KEY_LINE.search(line):
            keep.extend(range(index, min(index + 3, len(lines))))
    keep = sorted(set(keep))
    head = "\n".join(lines[i] for i in keep).strip()
    if len(head) > limit * 0.6:
        head = head[: int(limit * 0.6)].rstrip() + " ..."
    separator = "\n--- end of output ---\n" if head else ""
    tail = "\n".join(lines).strip()
    tail_budget = limit - len(head) - len(separator)
    tail = tail[-tail_budget:] if tail_budget > 0 else ""
    return (head + separator + tail) if head else tail


# --- X-020: a quiet machine for a timing-sensitive check ----------------------------------------------------------------

# Checks whose bound is a latency: a busy machine moves them. Matched in the check's command (script or test module).
TIMING_SENSITIVE = ("w_watchdog", "test_cosmos_watchdog", "speed_limits", "test_cosmos_speed_limits")
QUIET_PCT = 30.0      # outside processes may use up to this share of the whole machine's CPU
MAX_WAIT_S = 900.0    # then the check runs anyway, and its evidence says the machine was busy
WINDOW_S = 2.0        # one load sample
ENV_QUIET_PCT, ENV_MAX_WAIT, ENV_WINDOW = "COSMOS_GATE_QUIET_PCT", "COSMOS_GATE_QUIET_MAX_WAIT_S", "COSMOS_GATE_QUIET_WINDOW_S"


def is_timing_sensitive(step: dict[str, Any]) -> bool:
    text = " ".join(str(part) for part in step.get("argv") or [])
    return any(marker in text for marker in TIMING_SENSITIVE)


def _cpu_seconds(pid: int) -> Optional[float]:
    from tools import cosmos_check_runner  # lazy: a large module, needed only when the load is measured
    return cosmos_check_runner._process_cpu_seconds(pid)


def snapshot() -> dict[int, dict[str, Any]]:
    """pid -> {name, ppid, cpu_s}: every process and the CPU seconds it has used so far. In-process (no process started)."""
    if os.name == "nt":
        table = {}
        for row in cosmos_proc.process_table():
            table[row["pid"]] = {"name": row["name"], "ppid": row["ppid"], "cpu_s": _cpu_seconds(row["pid"])}
        return table
    from tools import cosmos_run_monitor
    ok, table, _how = cosmos_run_monitor.platform_snapshot()
    return {pid: {"name": row.get("name", ""), "ppid": row.get("ppid", 0), "cpu_s": row.get("cpu_s")}
            for pid, row in table.items()} if ok else {}


def own_tree(table: dict[int, dict[str, Any]], root: int) -> set[int]:
    children: dict[int, list[int]] = {}
    for pid, row in table.items():
        children.setdefault(row["ppid"], []).append(pid)
    tree, stack = {root}, [root]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in tree:
                tree.add(child)
                stack.append(child)
    return tree


def sample(window_s: float = WINDOW_S, root: Optional[int] = None,
           sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Two process snapshots ``window_s`` apart. Returns the share of the whole machine's CPU used by processes outside the
    gate's own tree, and the top five of them (name, pid, share). Share is of all cores: 100 means every core is busy."""
    cores = os.cpu_count() or 1
    first_at, first = time.time(), snapshot()
    sleep(window_s)
    second_at, second = time.time(), snapshot()
    wall = max(second_at - first_at, 1e-6)
    mine = own_tree(second or first, root or os.getpid())
    rows = []
    for pid, row in second.items():
        before = first.get(pid)
        if pid in mine or before is None or row["cpu_s"] is None or before["cpu_s"] is None:
            continue
        share = max(0.0, (row["cpu_s"] - before["cpu_s"]) / wall / cores * 100.0)
        if share > 0.05:
            rows.append({"pid": pid, "name": row["name"], "pct": round(share, 1)})
    rows.sort(key=lambda r: -r["pct"])
    return {"outside_pct": round(sum(r["pct"] for r in rows), 1), "top": rows[:5], "cores": cores, "window_s": round(wall, 2)}


def settings() -> tuple[float, float, float]:
    def number(name: str, default: float) -> float:
        try:
            return float(os.environ.get(name, default))
        except ValueError:
            return default
    return number(ENV_QUIET_PCT, QUIET_PCT), number(ENV_MAX_WAIT, MAX_WAIT_S), number(ENV_WINDOW, WINDOW_S)


def wait_for_quiet(max_wait_s: Optional[float] = None, quiet_pct: Optional[float] = None, window_s: Optional[float] = None,
                   root: Optional[int] = None) -> dict[str, Any]:
    """Sample the machine until the outside load is at or under ``quiet_pct``, for at most ``max_wait_s``. Returns
    {quiet, waited_s, samples, last}: ``last`` is the final sample (the outside processes the wait was about)."""
    default_pct, default_wait, default_window = settings()
    quiet_pct = default_pct if quiet_pct is None else quiet_pct
    max_wait_s = default_wait if max_wait_s is None else max_wait_s
    window_s = default_window if window_s is None else window_s
    started = time.time()
    taken = 0
    peak: dict[str, Any] = {"outside_pct": 0.0, "top": [], "cores": os.cpu_count() or 1, "window_s": window_s}
    while True:
        last = sample(window_s, root)
        taken += 1
        if last["outside_pct"] >= peak["outside_pct"]:
            peak = last
        waited = time.time() - started
        quiet = last["outside_pct"] <= quiet_pct
        if quiet or waited >= max_wait_s:
            return {"quiet": quiet, "waited_s": round(waited, 1), "samples": taken, "last": last, "peak": peak,
                    "quiet_pct": quiet_pct}


def describe(wait: dict[str, Any]) -> str:
    """One line for the evidence: how long the gate waited and which outside processes were using the machine."""
    last, peak = wait["last"], wait["peak"]

    def who(sample_: dict[str, Any]) -> str:
        return ", ".join(f"{row['name']} (pid {row['pid']}) {row['pct']}%" for row in sample_["top"]) or "none measurable"
    if wait["quiet"]:
        if wait["samples"] == 1:
            return f"machine quiet at the start (outside load {last['outside_pct']}% of {last['cores']} cores)"
        return (f"waited {wait['waited_s']} s for a quiet machine ({wait['samples']} samples); outside load peaked at "
                f"{peak['outside_pct']}%: {who(peak)}; it was quiet ({last['outside_pct']}%) when the check started")
    return (f"the machine was still busy after {wait['waited_s']} s (outside load {last['outside_pct']}% of {last['cores']} "
            f"cores, over the {wait['quiet_pct']}% limit): {who(peak)}. This check measures a latency: a failure may be this "
            "load, not the code; judge it again when the machine is quiet (cosmos gate requeue)")


def lower_priority() -> str:
    """Run this process, and every process it starts, at below-normal priority, so the gate's heavy jobs yield the CPU to the
    owner's interactive work. Windows: SetPriorityClass (children inherit it). POSIX: nice. Returns what was done."""
    if os.environ.get("COSMOS_GATE_PRIORITY") != "below_normal":
        return "unchanged (set COSMOS_GATE_PRIORITY=below_normal to yield the CPU to interactive work)"
    try:
        if os.name == "nt":
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            if kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00004000):  # BELOW_NORMAL_PRIORITY_CLASS
                return "below normal"
            return "unchanged (SetPriorityClass failed)"
        if os.nice(0) < 5:
            os.nice(5)
        return "nice +5"
    except (OSError, AttributeError) as exc:
        return f"unchanged ({type(exc).__name__})"


def priority_class() -> Optional[int]:
    """This process's Windows priority class (0x4000 is below normal), or its nice value on POSIX. For tests and the demo."""
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.GetPriorityClass.argtypes = [ctypes.c_void_p]
        return int(kernel32.GetPriorityClass(kernel32.GetCurrentProcess()))
    return os.nice(0)
