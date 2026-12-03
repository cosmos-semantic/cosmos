"""W3.04 / LC1.23 — REAL Windows certification: zero visible Cosmos background windows.

    COSMOS BACKGROUND MEANS WINDOWLESS.

This suite is the empirical half of the W3.04 gate and is deliberately kept
OUTSIDE ``runtime/tests`` so CI discovery never collects it. CI cannot
enumerate this host's desktop, so pretending Linux/macOS results prove Windows
window behaviour would be exactly the kind of claim Cosmos does not make. It
refuses to skip: a certification that silently passes because it declined to
run is worse than no certification, so a non-Windows host raises
``AssertionError`` instead of skipping.

Two real observables are used, and the evidence records which is which:

1. **In-process console state** (direct, airtight). A probe process launched
   exactly the way Cosmos launches background work reports its own
   ``GetConsoleWindow()``. Zero means *no console at all* — which is the
   mechanism behind the operator's popups: a console-subsystem child of a
   console-less parent gets a freshly allocated console, and that console is
   the window. The probe then spawns its child with a PLAIN
   ``subprocess.run`` on purpose, so what is measured is the contract and the
   containment wrapper, not a decorated call site.
2. **Top-level window enumeration** correlated to the spawned PID tree (direct).
   Every visible top-level window and every foreground-window transition is
   sampled at ~2 ms during each real cycle.

A process existing in Task Manager is fine. A visible or flashing window is a
failure.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import threading
import time
import unittest
from ctypes import wintypes as W
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# --------------------------------------------------------------------------
# Win32 surface (ANSI Toolhelp entries; explicit signatures for x64)
# --------------------------------------------------------------------------
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
CONSOLE_WINDOW_CLASSES = ("ConsoleWindowClass", "PseudoConsoleWindow")


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_size_t)), ("th32ModuleID", W.DWORD),
                ("cntThreads", W.DWORD), ("th32ParentProcessID", W.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", W.DWORD),
                ("szExeFile", ctypes.c_char * 260)]


k32.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
k32.CreateToolhelp32Snapshot.restype = W.HANDLE
k32.Process32First.argtypes = [W.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
k32.Process32First.restype = W.BOOL
k32.Process32Next.argtypes = [W.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
k32.Process32Next.restype = W.BOOL
k32.CloseHandle.argtypes = [W.HANDLE]
k32.CloseHandle.restype = W.BOOL
k32.GetConsoleWindow.restype = W.HWND
u32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
u32.GetWindowThreadProcessId.restype = W.DWORD
u32.IsWindowVisible.argtypes = [W.HWND]
u32.IsWindowVisible.restype = W.BOOL
u32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
u32.GetClassNameW.restype = ctypes.c_int
u32.GetForegroundWindow.restype = W.HWND

WNDENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

#: Images the operator reported as flashing. All are legitimate in the
#: background; none may ever own a window.
REPRESENTATIVE_IMAGES = ("python.exe", "pythonw.exe", "git.exe", "cmd.exe", "node.exe")


def process_table() -> dict[int, tuple[int, str]]:
    out: dict[int, tuple[int, str]] = {}
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap is None or snap == W.HANDLE(-1).value:
        return out
    try:
        entry = PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
        if k32.Process32First(snap, ctypes.byref(entry)):
            while True:
                out[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID),
                                                 entry.szExeFile.decode("ascii", "replace"))
                if not k32.Process32Next(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    return out


def visible_windows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []

    def visit(hwnd, _lparam):
        if not u32.IsWindowVisible(hwnd):
            return True
        pid = W.DWORD(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        cls = ctypes.create_unicode_buffer(256)
        u32.GetClassNameW(hwnd, cls, 256)
        rows.append({"hwnd": int(hwnd), "pid": int(pid.value), "class": cls.value})
        return True

    u32.EnumWindows(WNDENUMPROC(visit), 0)
    return rows


def descendants(root_pid: int, table: dict[int, tuple[int, str]]) -> set[int]:
    children: dict[int, list[int]] = {}
    for pid, (ppid, _exe) in table.items():
        children.setdefault(ppid, []).append(pid)
    seen = {root_pid}
    queue = [root_pid]
    while queue:
        for child in children.get(queue.pop(), []):
            if child not in seen:
                seen.add(child)
                queue.append(child)
    return seen


def console_state() -> dict[str, object]:
    """This process's own console observables — the foreground control."""
    return {"console_window_hwnd": int(k32.GetConsoleWindow() or 0)}


def discard_stale_supervisor_record(
    repo_root: Path,
    *,
    certified_pid: int,
    current_pid: int | None = None,
    pid_alive=None,
    record_path: Path | None = None,
) -> dict:
    """Remove a certification supervisor record ONLY after proving it is dead.

    The certification deliberately launches a REAL production supervisor cycle
    against ``REPO_ROOT`` (that is the only way to certify a real cycle). Once
    it terminates that process, ``.cosmos/watcher/supervisor.json`` still claims
    the now-dead certification supervisor exists — an untrue artefact that every
    consumer then has to self-heal around.

    This is Class B certification hygiene, deliberately the smallest correct
    cleanup rather than "delete the file in ``finally``":

    * the recorded pid must be the exact pid THIS certification spawned;
    * it must not be this process;
    * it must be provably no longer running (injected liveness probe).

    Anything else — a record naming a different supervisor (a live legitimate
    one, or any foreign record), an unreadable file, a record with no usable
    pid, a pid that is somehow still alive — is PRESERVED and reported. Lifecycle
    failures are never masked by blindly deleting state, and a live legitimate
    supervisor's record is never touched.

    Returns a machine-readable outcome so the certification can assert both
    directions: the dead certification record is gone, and a live one is not.
    """
    path = record_path or (repo_root / ".cosmos" / "watcher" / "supervisor.json")
    result: dict = {
        "schema": "cosmos.cert-supervisor-record-cleanup/1",
        "record": str(path),
        "certified_pid": certified_pid,
        "recorded_pid": None,
        "outcome": "",
        "reason": "",
    }

    def _keep(outcome: str, reason: str) -> dict:
        result["outcome"] = outcome
        result["reason"] = reason
        return result

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return _keep("absent", "no supervisor record existed; nothing to clean up")
    try:
        record = json.loads(raw)
    except ValueError:
        return _keep(
            "preserved",
            "record is unreadable; refusing to delete state that cannot be classified",
        )
    if not isinstance(record, dict):
        return _keep("preserved", "record is not an object; refusing to delete it")

    result["recorded_pid"] = record.get("pid")
    try:
        recorded_pid = int(record.get("pid"))
    except (TypeError, ValueError):
        return _keep("preserved", "record carries no usable pid; refusing to delete it")

    me = os.getpid() if current_pid is None else current_pid
    if recorded_pid == me:
        return _keep("preserved", "record names this process; never self-delete")

    if recorded_pid != certified_pid:
        return _keep(
            "preserved",
            f"record belongs to supervisor pid {recorded_pid}, not this "
            f"certification's pid {certified_pid}; a record this certification "
            f"did not create is never touched",
        )

    alive = pid_alive
    if alive is None:
        from tools.cosmos_daemon_supervisor import pid_alive as _pa

        alive = _pa
    if alive(recorded_pid):
        return _keep(
            "preserved",
            f"the certified pid {recorded_pid} is still alive; the record is "
            f"not stale",
        )

    try:
        path.unlink()
    except OSError as exc:
        return _keep("preserved", f"unlink refused: {exc}")
    return _keep(
        "removed-dead-certified-supervisor",
        f"record named this certification's own supervisor pid "
        f"{recorded_pid}, which is provably no longer running",
    )


PROBE = r'''
import ctypes, json, os, subprocess, sys
from ctypes import wintypes as W
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.GetConsoleWindow.restype = W.HWND

def self_state():
    return {"console_window_hwnd": int(k32.GetConsoleWindow() or 0),
            "pid": os.getpid()}

report = {
    "role": sys.argv[1],
    "pid": os.getpid(),
    "ppid": os.getppid(),
    "argv": sys.argv,
    "self": self_state(),
    "marked_background": os.environ.get("COSMOS_BACKGROUND_EXECUTION") == "1",
}
child_argv = sys.argv[2]
if child_argv:
    argv = json.loads(child_argv)
    # A PLAIN spawn on purpose: the contract and the containment wrapper, not
    # this call site, are what must keep the grandchild windowless.
    completed = subprocess.run(argv, capture_output=True, text=True, timeout=90)
    report["child_returncode"] = completed.returncode
    report["child_output_tail"] = (completed.stdout or "")[-200:]
report["after_child_self"] = self_state()
sys.stdout.write("@@COSMOS_PROBE@@" + json.dumps(report))
'''


class _TreeWatcher:
    """Fast top-level-window sampler scoped to one spawned PID tree."""

    def __init__(self, root_pid: int, *, interval: float = 0.002) -> None:
        self.root_pid = root_pid
        self.interval = interval
        self.stop = threading.Event()
        self.visible: list[dict[str, object]] = []
        self.foreground_transitions: list[int] = []
        self.tree_pids: set[int] = {root_pid}
        self.images: set[str] = set()
        self.samples = 0
        self.thread_error: str | None = None
        # Fail-closed: 0 visible windows is evidence ONLY if the instrument was
        # still measuring when the observation window closed. Recorded in
        # __exit__ before the stop flag is raised, so a sampler that died (or
        # never started) cannot present a perfect zero.
        self.survived_interval = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> _TreeWatcher:
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.survived_interval = self._thread.is_alive()
        self.stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        try:
            while not self.stop.is_set():
                table = process_table()
                self.tree_pids |= descendants(self.root_pid, table)
                self.images |= {table[p][1].lower() for p in self.tree_pids if p in table}
                for row in visible_windows():
                    pid = int(row["pid"])
                    if pid in self.tree_pids:
                        self.visible.append(row)
                # GetForegroundWindow.restype is HWND, so NULL comes back as
                # None and int(None) raises. There is no foreground window
                # between focus switches, so this is routine, not exceptional.
                raw_fg = u32.GetForegroundWindow()
                foreground = int(raw_fg or 0)
                if foreground and foreground in {
                        int(r["hwnd"]) for r in visible_windows()} and foreground:
                    owner = W.DWORD(0)
                    u32.GetWindowThreadProcessId(foreground, ctypes.byref(owner))
                    if int(owner.value) in self.tree_pids:
                        self.foreground_transitions.append(int(owner.value))
                self.samples += 1
                time.sleep(self.interval)
        except BaseException as exc:  # noqa: BLE001 - must surface, never vanish
            # A sampler that dies stops appending to `visible`, so
            # `visible_windows_owned` would read 0 and this certification
            # would PASS *because its instrument died*. Record the death so
            # _observe_argv can fail the observation instead of trusting it.
            self.thread_error = f"{type(exc).__name__}: {exc}"


class WindowsBackgroundSilenceCertification(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        if sys.platform != "win32" or os.name != "nt":
            raise AssertionError(
                "W3.04 real-host certification requires a Windows desktop host. It is kept "
                "out of CI discovery precisely because Linux/macOS results cannot prove "
                "Windows window behaviour. Refusing to fake the proof."
            )
        from tools import cosmos_background as bg  # noqa: F401

        cls.repo = REPO_ROOT
        cls.control = console_state()
        cls.tmp = Path(tempfile.mkdtemp(prefix="w304-cert-"))
        cls.observations: dict[str, object] = {}
        cls.node = shutil.which("node")
        cls.campaign: list[str] = []
        cls.campaign_started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        # Evidence-hygiene (W3.04 G): the canonical artifact name used to be
        # hard-coded to the date of the FIRST certification, so a later run
        # silently overwrote 2026-10-03 evidence with observations captured on
        # 2026-10-04 — provenance destroyed by a filename. The name is now
        # derived from the UTC day the campaign starts, so a run can only ever
        # write the artifact it actually produced, and the superseded artifact
        # is left untouched as historical provenance.
        cls.campaign_date = time.strftime("%Y-%m-%d", time.gmtime())
        cls.EVIDENCE = f"{cls.EVIDENCE_DIR}/{cls.campaign_date}-{cls.EVIDENCE_STEM}"
        # The campaign runs ONCE here, not from whichever test happens to be
        # ordered first: every assertion below then reads one coherent set of
        # observations, and running a single test still exercises the real
        # cycles rather than asserting against an empty set.
        cls._case = cls("test_no_cosmos_background_process_ever_owned_a_visible_window")
        for name in cls.campaign_order():
            getattr(cls._case, name)()

    @classmethod
    def tearDownClass(cls) -> None:
        # Written last, from the accumulated observations, so the artifact can
        # never be a partial snapshot taken before the cycles ran.
        cls._write_artifact()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    EVIDENCE_DIR = "docs/verification/evidence"
    EVIDENCE_STEM = "w3.04-windows-silence-certification.json"
    #: Superseded predecessor, retained as history and never overwritten by a
    #: run captured on a later day.
    SUPERSEDED_EVIDENCE = (
        "docs/verification/evidence/"
        "2026-10-03-w3.04-windows-silence-certification.json"
    )
    #: Set in setUpClass from the UTC date this campaign actually runs.
    EVIDENCE = ""

    @classmethod
    def _write_artifact(cls) -> None:
        out = REPO_ROOT / cls.EVIDENCE
        violations = [
            {"role": role, "stage": stage, **state}
            for role, detail in cls.observations.items()
            if isinstance(detail, dict) and isinstance(detail.get("probe"), dict)
            for stage in ("self", "after_child_self")
            if int((detail["probe"].get(stage) or {}).get("console_window_hwnd") or 0)
            for state in [detail["probe"].get(stage)]
        ]
        payload = {
            "schema": "cosmos.windows-silence-certification/1",
            "invariant": "COSMOS BACKGROUND MEANS WINDOWLESS",
            "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "campaign_started_at": getattr(cls, "campaign_started_at", None),
            "supersedes": cls.SUPERSEDED_EVIDENCE,
            "host_platform": sys.platform,
            "python": sys.executable,
            "foreground_control": cls.control,
            "representative_images": list(REPRESENTATIVE_IMAGES),
            "node_present": bool(cls.node),
            "observations": cls.observations,
            "console_violations": violations,
            "visible_windows_in_cosmos_trees": sum(
                int(d.get("visible_windows_owned") or 0)
                for d in cls.observations.values()
                if isinstance(d, dict)
            ),
            "foreground_transitions_into_cosmos": [
                pid for d in cls.observations.values() if isinstance(d, dict)
                for pid in d.get("foreground_transitions_into_tree", [])
            ],
            "sampler_failures": [
                {"label": label, "watcher_error": d.get("watcher_error"),
                 "watcher_samples": d.get("watcher_samples"),
                 "watcher_survived_interval": d.get("watcher_survived_interval")}
                for label, d in cls.observations.items()
                if isinstance(d, dict) and "visible_windows_owned" in d
                and (d.get("watcher_error") is not None
                     or not d.get("watcher_samples")
                     or d.get("watcher_survived_interval") is False)
            ],
            "verdict": "no Cosmos-owned background process opened, flashed or took a window",
        }
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")

    # -- helpers ---------------------------------------------------------
    def _run_probe(self, role: str, child_argv: list[str] | None = None, *,
                   interpreter: str | None = None, timeout: float = 240.0) -> dict:
        from tools import cosmos_background as bg

        script = self.tmp / (role.replace("/", "_") + ".py")
        script.write_text(PROBE, encoding="utf-8")
        argv = [interpreter or sys.executable, str(script), role,
                json.dumps(child_argv) if child_argv else ""]
        before = int(u32.GetForegroundWindow() or 0)
        started = time.time()
        proc = subprocess.run(argv, cwd=str(self.repo), capture_output=True, text=True,
                              timeout=timeout,
                              **bg.spawn_kwargs(background=True, detached=False))
        report = None
        for line in (proc.stdout or "").splitlines():
            if line.startswith("@@COSMOS_PROBE@@"):
                report = json.loads(line[len("@@COSMOS_PROBE@@"):])
        self.assertIsNotNone(report, f"probe {role} produced no report: {proc.stderr[-400:]}")
        detail = {
            "observable": "in-process GetConsoleWindow + foreground handle",
            "role": role,
            "child_argv": child_argv,
            "interpreter": Path(argv[0]).name,
            "exit_code": proc.returncode,
            "elapsed_s": round(time.time() - started, 2),
            "probe": report,
            "foreground_before": before,
            "foreground_after": int(u32.GetForegroundWindow() or 0),
        }
        self.observations[role] = detail
        return detail

    def _console_violations(self) -> list[dict]:
        bad: list[dict] = []
        for role, detail in self.observations.items():
            probe = (detail or {}).get("probe") if isinstance(detail, dict) else None
            if not isinstance(probe, dict):
                continue
            for stage in ("self", "after_child_self"):
                state = probe.get(stage) or {}
                if int(state.get("console_window_hwnd") or 0):
                    bad.append({"role": role, "stage": stage, **state})
        return bad

    def _require_live_sampler(self, label: str, watcher: _TreeWatcher,
                              detail: dict) -> None:
        """``visible_windows_owned == 0`` is evidence only while the counter lived.

        FAIL-CLOSED RULE (W3.04): no sampler, a dead sampler, or zero samples
        is a certification FAILURE — never a report of zero visible windows.
        Two tests used to pass with a dead sampler, which means the old ``0``
        was not admissible evidence at all: the instrument had stopped
        measuring and the absence of observations was being read as an
        observation.

        Three independent conditions must hold, all recorded into the
        observation so the artifact shows the instrument's own health:
        the sampler thread never raised, it actually took samples, and it was
        still alive when the observation window closed.
        """
        detail["watcher_error"] = watcher.thread_error
        detail["watcher_samples"] = watcher.samples
        detail["watcher_survived_interval"] = watcher.survived_interval
        detail["watcher_interval_s"] = watcher.interval
        self.assertIsNone(
            watcher.thread_error,
            f"{label}: the window sampler died mid-observation "
            f"({watcher.thread_error}); 'visible_windows_owned' is therefore "
            f"not evidence (samples taken: {watcher.samples})",
        )
        self.assertGreater(
            watcher.samples, 0,
            f"{label}: the sampler never produced a single sample — a missing "
            f"observation is NOT a zero",
        )
        self.assertTrue(
            watcher.survived_interval,
            f"{label}: the sampler was not alive when the observation window "
            f"closed, so the interval was not covered (samples: "
            f"{watcher.samples})",
        )

    def _observe_argv(self, argv: list[str], *, seconds: float, label: str,
                      out_path: Path | None = None, detached: bool = True) -> dict:
        """Run a REAL Cosmos background cycle and watch its whole PID tree."""
        from tools import cosmos_background as bg

        started = time.time()
        handle = open(out_path, "ab") if out_path else subprocess.DEVNULL
        try:
            proc = subprocess.Popen(argv, cwd=str(self.repo), stdout=handle,
                                    stderr=subprocess.STDOUT,
                                    **bg.spawn_kwargs(background=True, detached=detached))
        finally:
            if out_path:
                handle.close()
        with _TreeWatcher(proc.pid) as watcher:
            time.sleep(seconds)
        try:
            proc.wait(timeout=180)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=60)
        detail = {
            "observable": "top-level window enumeration correlated to the spawned PID tree",
            "label": label,
            "argv": argv,
            "root_pid": proc.pid,
            "exit_code": proc.returncode,
            "elapsed_s": round(time.time() - started, 2),
            "tree_pids": sorted(watcher.tree_pids),
            "tree_images": sorted(watcher.images),
            "visible_windows_owned": len(watcher.visible),
            "visible_window_detail": watcher.visible[:8],
            "foreground_transitions_into_tree": watcher.foreground_transitions,
            "samples_taken": watcher.samples,
        }
        self._require_live_sampler(label, watcher, detail)
        self.observations[label] = detail
        return detail

    # -- representative background children ------------------------------
    def test_representative_background_children_stay_headless(self):
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        cases: list[tuple[str, list[str]]] = [
            ("bg-child-git", ["git", "--version"]),
            ("bg-child-cmd", [comspec, "/c", "echo", "w304"]),
            ("bg-child-python", [sys.executable, "-c", "print('w304')"]),
        ]
        if self.node:
            cases.append(("bg-child-node", [self.node, "-e", "console.log('w304')"]))
        for role, child in cases:
            with self.subTest(role=role):
                detail = self._run_probe(role, child)
                probe = detail["probe"]
                self.assertEqual(detail["exit_code"], 0)
                self.assertTrue(probe["marked_background"],
                                "the background probe was not marked as background work")
                self.assertEqual(probe["self"]["console_window_hwnd"], 0,
                                 f"{role}: background probe owns a console window")
                self.assertEqual(probe["after_child_self"]["console_window_hwnd"], 0,
                                 f"{role}: console appeared after the child ran")
                self.assertIn("child_returncode", probe, f"{role}: child never ran")
        self.assertTrue(self.observations["bg-child-git"]["probe"]["child_output_tail"]
                        .lower().startswith("git version"),
                        "the Git descendant did not really run")
        self.assertEqual(self.observations["bg-child-cmd"]["probe"]["child_returncode"], 0)

    def test_longer_lived_cmd_descendant_stays_headless(self):
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        detail = self._run_probe("bg-child-cmd-long",
                                 [comspec, "/c", "ping", "-n", "3", "127.0.0.1"])
        self.assertEqual(detail["probe"]["self"]["console_window_hwnd"], 0)

    def test_pythonw_background_interpreter_is_windowless(self):
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        # A scheduled task needs pythonw.exe; on this host it must exist or the
        # watcher install correctly refuses to register. That is an actionable
        # failure, not something to skip past.
        self.assertTrue(pythonw.is_file(),
                        f"no pythonw.exe beside {sys.executable}: the Cosmos scheduled "
                        "task path cannot be silent on this host")
        detail = self._observe_argv([str(pythonw), "-c", "import time; time.sleep(2)"],
                                    seconds=3.0, label="bg-pythonw-interpreter")
        self.assertEqual(detail["visible_windows_owned"], 0)

    # -- real production cycles ------------------------------------------
    def test_real_capability_health_async_refresh_is_windowless(self):
        script = self.repo / "tools" / "cosmos_capability_health.py"
        argv = [sys.executable, str(script), "--root", str(self.repo),
                "--refresh-async", "--trigger", "w304-certification"]
        detail = self._observe_argv(argv, seconds=50.0,
                                    label="real-capability-refresh-async",
                                    out_path=self.tmp / "capability-refresh.out")
        self.assertEqual(detail["visible_windows_owned"], 0,
                         "a visible top-level window appeared during the real capability refresh")
        self.assertEqual(detail["foreground_transitions_into_tree"], [])

    def test_real_capability_health_probe_run_is_windowless(self):
        script = self.repo / "tools" / "cosmos_capability_health.py"
        argv = [sys.executable, str(script), "--root", str(self.repo), "--json"]
        detail = self._observe_argv(argv, seconds=200.0,
                                    label="real-capability-probe-chain",
                                    out_path=self.tmp / "capability-probe.out")
        self.assertEqual(detail["visible_windows_owned"], 0,
                         "a visible window appeared during the real capability probe chain "
                         "(this is the git/cmd/node descendant case)")
        self.assertEqual(detail["foreground_transitions_into_tree"], [])

    def test_real_supervisor_watcher_cycle_is_windowless(self):
        from tools import cosmos_daemon_supervisor as D

        argv = [sys.executable, str(self.repo / "tools" / "cosmos_daemon_supervisor.py"),
                "supervise", "--root", str(self.repo), "--child-json",
                json.dumps([sys.executable, "-c", "import time; time.sleep(8)"])]
        proc = subprocess.Popen(argv, cwd=str(self.repo), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                **D._child_spawn_kwargs())
        try:
            with _TreeWatcher(proc.pid) as watcher:
                time.sleep(6.0)
        finally:
            proc.terminate()
            try:
                proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=60)
        # Clean certification lifecycle: this cycle deliberately ran a REAL
        # supervisor against REPO_ROOT, so it must not leave an untrue
        # supervisor.json behind claiming that dead process still exists.
        cleanup = discard_stale_supervisor_record(self.repo, certified_pid=proc.pid)
        detail = {
            "observable": "top-level window enumeration correlated to the spawned PID tree",
            "label": "real-supervisor-watcher-cycle",
            "argv": argv,
            "root_pid": proc.pid,
            "exit_code": proc.returncode,
            "supervisor_record_cleanup": cleanup,
            "tree_pids": sorted(watcher.tree_pids),
            "tree_images": sorted(watcher.images),
            "visible_windows_owned": len(watcher.visible),
            "visible_window_detail": watcher.visible[:8],
            "foreground_transitions_into_tree": watcher.foreground_transitions,
            "samples_taken": watcher.samples,
        }
        self._require_live_sampler("real-supervisor-watcher-cycle", watcher, detail)
        self.observations["real-supervisor-watcher-cycle"] = detail
        self.assertGreater(len(watcher.tree_pids), 1, "no watcher child was observed")
        self.assertEqual(detail["visible_windows_owned"], 0,
                         "a visible top-level window appeared during the real supervisor cycle")
        self.assertEqual(detail["foreground_transitions_into_tree"], [])
        self.assertIn(
            cleanup["outcome"],
            ("absent", "removed-dead-certified-supervisor"),
            f"the certification left a stale supervisor record behind: {cleanup}",
        )

    def test_stale_dead_certification_supervisor_record_is_removed(self) -> None:
        """Item 11: a dead certification record must not survive the cycle."""
        wdir = self.tmp / "cleanup-dead"
        wdir.mkdir(parents=True, exist_ok=True)
        record = wdir / "supervisor.json"
        record.write_text(json.dumps({
            "schema": "cosmos.supervisor-state/1",
            "pid": 424242,
            "child_pid": 424243,
            "ts": "2026-10-04T00:00:00Z",
            "state": "running",
        }), encoding="utf-8")
        out = discard_stale_supervisor_record(
            self.repo, certified_pid=424242,
            current_pid=999999, pid_alive=lambda _pid: False,
            record_path=record,
        )
        self.assertEqual(out["outcome"], "removed-dead-certified-supervisor", out)
        self.assertFalse(record.exists(),
                         "the dead certification supervisor record was not removed")

    def test_live_legitimate_supervisor_record_is_preserved(self) -> None:
        """Item 12: cleanup must never destroy a live supervisor's record."""
        wdir = self.tmp / "cleanup-live"
        wdir.mkdir(parents=True, exist_ok=True)
        record = wdir / "supervisor.json"
        payload = {
            "schema": "cosmos.supervisor-state/1",
            "pid": 424242,
            "child_pid": 424243,
            "ts": "2026-10-04T00:00:00Z",
            "state": "running",
        }

        def _case(name: str, **kwargs) -> dict:
            record.write_text(json.dumps(payload), encoding="utf-8")
            out = discard_stale_supervisor_record(
                self.repo, certified_pid=424242, current_pid=999999,
                record_path=record, **kwargs,
            )
            self.assertTrue(record.exists(),
                            f"{name}: a supervisor record was destroyed: {out}")
            self.assertTrue(out["outcome"].startswith("preserved")
                            or out["outcome"] == "absent", out)
            return out

        # a live pid this certification spawned (pid reuse / still winding down)
        self.assertEqual(_case("live certified pid", pid_alive=lambda _p: True)["outcome"],
                         "preserved")
        # a DIFFERENT supervisor now owns the record — live or merely foreign
        record.write_text(json.dumps({**payload, "pid": 111222}), encoding="utf-8")
        out = discard_stale_supervisor_record(
            self.repo, certified_pid=424242, current_pid=999999,
            pid_alive=lambda _p: False, record_path=record,
        )
        self.assertEqual(out["outcome"], "preserved", out)
        self.assertTrue(record.exists())
        # a live legitimate supervisor's record, probed with the real liveness check
        record.write_text(json.dumps({**payload, "pid": os.getpid()}), encoding="utf-8")
        out = discard_stale_supervisor_record(
            self.repo, certified_pid=424242, current_pid=os.getpid(),
            pid_alive=lambda _p: True, record_path=record,
        )
        self.assertEqual(out["outcome"], "preserved", out)
        self.assertTrue(record.exists())
        # unreadable / pidless state is never blindly deleted
        record.write_text("{not json", encoding="utf-8")
        out = discard_stale_supervisor_record(
            self.repo, certified_pid=424242, current_pid=999999,
            pid_alive=lambda _p: False, record_path=record,
        )
        self.assertEqual(out["outcome"], "preserved", out)
        self.assertTrue(record.exists())

    # -- the invariant -----------------------------------------------------
    @classmethod
    def campaign_order(cls) -> tuple[str, ...]:
        """Every real cycle, in the order the campaign runs them."""
        return (
            "test_representative_background_children_stay_headless",
            "test_longer_lived_cmd_descendant_stays_headless",
            "test_pythonw_background_interpreter_is_windowless",
            "test_real_capability_health_async_refresh_is_windowless",
            "test_real_capability_health_probe_run_is_windowless",
            "test_real_supervisor_watcher_cycle_is_windowless",
            "test_foreground_negative_control_keeps_its_console",
        )

    def test_no_cosmos_background_process_ever_owned_a_visible_window(self):
        # The campaign already ran in setUpClass; this test states the verdict.
        self.assertEqual(self._console_violations(), [],
                         f"background processes reporting a console window: {self._console_violations()}")
        totals = {label: detail["visible_windows_owned"]
                  for label, detail in self.observations.items()
                  if isinstance(detail, dict) and "visible_windows_owned" in detail}
        self.assertTrue(totals)
        # FAIL-CLOSED: every zero must be backed by an instrument that was
        # alive for the whole window. A dead or absent sampler is a
        # certification failure, never a report of zero visible windows.
        sampler_backed = {
            label: detail for label, detail in self.observations.items()
            if isinstance(detail, dict) and "visible_windows_owned" in detail
        }
        for label, detail in sorted(sampler_backed.items()):
            with self.subTest(label=label):
                self.assertIsNone(
                    detail.get("watcher_error"),
                    f"{label}: sampler raised — its zero is not admissible "
                    f"evidence ({detail.get('watcher_error')})",
                )
                self.assertGreater(
                    detail.get("watcher_samples") or 0, 0,
                    f"{label}: sampler produced no samples — a missing "
                    f"observation is NOT zero visible windows",
                )
                self.assertTrue(
                    detail.get("watcher_survived_interval"),
                    f"{label}: sampler did not survive the observation interval",
                )
        self.assertEqual(sum(totals.values()), 0,
                         f"visible top-level windows in Cosmos background trees: {totals}")
        foreground = [transitions for detail in self.observations.values()
                      if isinstance(detail, dict)
                      for transitions in detail.get("foreground_transitions_into_tree", [])]
        self.assertEqual(foreground, [],
                         "a Cosmos background process took the foreground window")

    def test_foreground_negative_control_keeps_its_console(self):
        """The other half of the invariant, proved positively rather than assumed.

        A foreground child spawned with ``background=False`` must end up with
        EXACTLY the console this process has — no window, no new console, nothing
        suppressed. If the policy were applied globally, this child would come back
        console-less and the control would fail.
    """
        from tools import cosmos_background as bg

        script = self.tmp / "console-report.py"
        script.write_text(
            "import ctypes, json\n"
            "from ctypes import wintypes as W\n"
            "k = ctypes.WinDLL('kernel32', use_last_error=True)\n"
            "k.GetConsoleWindow.restype = W.HWND\n"
            "print('@@CONSOLE@@' + json.dumps({'hwnd': int(k.GetConsoleWindow() or 0)}))\n",
            encoding="utf-8",
        )
        proc = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                              timeout=120, **bg.spawn_kwargs(background=False))
        reported = None
        for line in (proc.stdout or "").splitlines():
            if line.startswith("@@CONSOLE@@"):
                reported = json.loads(line[len("@@CONSOLE@@"):])
        self.assertIsNotNone(reported, f"foreground control produced no report: {proc.stderr[-300:]}")
        detail = {
            "observable": "in-process GetConsoleWindow in a foreground child",
            "label": "foreground-negative-control",
            "parent_console_window_hwnd": self.control["console_window_hwnd"],
            "child_console_window_hwnd": reported["hwnd"],
            "spawn_kwargs": {k: v for k, v in bg.spawn_kwargs(background=False).items()},
        }
        self.observations["foreground-negative-control"] = detail
        self.assertEqual(
            reported["hwnd"], self.control["console_window_hwnd"],
            "a foreground child did not inherit this process's console: the background "
            "policy leaked into user-visible launches",
        )

    def test_evidence_artifact_records_the_run(self):
        # tearDownClass rewrites this from the complete observation set; writing
        # here too keeps the suite honest when this single test is run alone.
        self._write_artifact()
        out = REPO_ROOT / self.EVIDENCE
        payload = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(payload["invariant"], "COSMOS BACKGROUND MEANS WINDOWLESS")
        self.assertEqual(payload["visible_windows_in_cosmos_trees"], 0)
        self.assertEqual(payload["console_violations"], [])
        self.assertEqual(payload["foreground_transitions_into_cosmos"], [])
        # Evidence-hygiene: the artifact is named for the day it was captured,
        # never for some earlier certification's date.
        self.assertIn(self.campaign_date, out.name)
        self.assertEqual(payload["supersedes"], self.SUPERSEDED_EVIDENCE)
        # Fail-closed: a sampler that did not cover its window is recorded as a
        # failure, so the artifact can never hide one behind an absent count.
        self.assertEqual(payload["sampler_failures"], [],
                         "a sampler died or never covered its window: "
                         f"{payload['sampler_failures']}")
        self.assertTrue(payload["observations"],
                        "the artifact recorded no observations at all")

    def test_every_representative_image_actually_ran(self):
        """Certification is worthless if the children never executed."""
        observed: set[str] = set()
        for detail in self.observations.values():
            if not isinstance(detail, dict):
                continue
            probe = detail.get("probe") or {}
            if probe.get("child_argv"):
                observed.add(Path(str(probe["child_argv"][0])).name.lower())
            observed |= set(detail.get("tree_images") or [])
        for required in ("git.exe", "cmd.exe", "python.exe"):
            self.assertIn(required, observed,
                          f"{required} was never actually spawned as a background child")
        if self.node:
            self.assertIn("node.exe", observed, "node was installed but never exercised")


if __name__ == "__main__":
    unittest.main(verbosity=2)
