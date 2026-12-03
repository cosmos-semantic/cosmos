"""The owner's recovery for the merge gate's state: re-queue the PRs whose verdict is stale (X-013, PR #373).

The gate can re-queue a PR itself (``cosmos gate requeue``, PR #373). Until that lands, the owner needs the same
recovery by hand, and a hand edit of the gate's state is exactly the failure X-013 names: a round runs for tens of
minutes and writes its verdicts at the end, so an edit made while a round is running is lost, and an edit that fails
halfway leaves the gate with a state file it cannot read.

So the recovery is done the safe way:

* **It refuses to run inside a heavy job.** ``COSMOS_GATE_HEAVY`` marks the processes that are inside a gate round (a
  round's own children inherit it). The gate's heavy-job helper does not take the lock again when it sees that variable,
  so a recovery started there would edit the gate's state while the round that owns the lock is still running, and the
  round's verdicts would overwrite the recovery. The recovery refuses instead of silently running without the lock.
* **It takes the gate's own locks**: the machine's heavy-job lock (the same file and the same OS primitive as the gate's
  heavy job) and the state's read-modify-write lock. The wait is bounded: when the machine is busy it gives up and says
  so, rather than queueing behind the gate forever.
* **It keeps a backup** of the state it replaces, writes the proposed state to a temporary file in the same folder, reads
  that file back and validates it, and only then replaces ``state.json`` atomically. A failed write or a failed
  validation leaves the original state exactly as it was.
* **It shows the absolute gate home** it edits and confirms it against the installed service (the service's own pid
  file and round record live in the home it uses; the recorded pid is checked for liveness).
* **It touches only the records it is given**, at most three in one recovery.

Usage:
    python -m tools.owner_requeue 392 394 395     # re-queue those PRs in the gate's state
    python -m tools.owner_requeue --selftest       # prove the safety behaviour on a throwaway gate home
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from tools import cosmos_gate as gate
from tools import cosmos_gate_fast as fast
from tools import cosmos_proc as subprocess

REPO = "Mbuso-Harvey/Cosmos"
MAX_RECORDS = 3             # the scope of one recovery: at most three records
STATE_FILE = "state.json"
STATE_LOCK = "state.lock"
HEAVY_LOCK = "heavy.lock"
DEFAULT_WAIT_S = 300.0      # how long the recovery waits for the gate's locks before it gives up


class Refusal(Exception):
    """The recovery did not run. Nothing was written."""


# --- the locks -------------------------------------------------------------------------------------------------------

def refuse_if_heavy() -> None:
    """Refuse to recover while a heavy job holds the machine.

    ``COSMOS_GATE_HEAVY`` is set in the environment of every process that is inside a gate round. The gate's heavy-job
    helper does not take the lock again when it sees that variable (a child of the holder would wait for its own
    parent), so a recovery started there would edit the gate's state while the round that owns the lock is still
    running, and that round's verdicts would overwrite the recovery. So the recovery refuses instead of silently
    running without the lock."""
    holder = os.environ.get(fast.HEAVY_ENV)
    if holder:
        raise Refusal(f"a heavy job is running ({holder}): {fast.HEAVY_ENV} is set, so this recovery would edit the "
                      f"gate's state without the heavy-job lock. Wait for the round to finish and run it again.")


@contextmanager
def locked(home: Path, wait_s: float = DEFAULT_WAIT_S) -> Iterator[dict[str, Any]]:
    """Hold the gate's own locks while the state is read, changed and written back.

    The heavy-job lock is the machine's lock (the same file and the same OS primitive as the gate's heavy job: a gate
    round holds it for the whole round, so the recovery waits for the machine). The state lock is the gate's
    read-modify-write lock, so a verdict written by the gate while the recovery reads the state is never lost.

    The wait is bounded. When the machine is busy the recovery gives up and says so; it does not queue behind the gate
    forever, and it writes nothing."""
    started = time.time()
    try:
        with fast.exclusive_file(home / HEAVY_LOCK, wait_s=wait_s):
            with fast.exclusive_file(home / STATE_LOCK, wait_s=wait_s):
                yield {"heavy_lock": str(home / HEAVY_LOCK), "state_lock": str(home / STATE_LOCK),
                       "waited_s": round(time.time() - started, 2)}
    except TimeoutError as exc:
        raise Refusal(f"the machine is busy: {exc}. The recovery takes the same heavy-job lock a gate round takes, so it "
                      f"waits for the round to finish and gives up after {wait_s:.0f} s. Nothing was written.") from exc


# --- the write -------------------------------------------------------------------------------------------------------

def _write_text(path: Path, payload: str) -> None:
    path.write_text(payload, encoding="utf-8")


def write_state_atomically(path: Path, data: Any, *, write: Optional[Callable[[Path, str], None]] = None) -> None:
    """Replace the gate's state file so a reader never sees half a file and a failure leaves the original untouched.

    The proposed state is written to a temporary file in the same folder (the same volume, so the replace is atomic),
    read back from disk and validated, and only then replaces the original. A failed write or a failed validation
    removes the temporary file and leaves the original state exactly as it was."""
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    payload = json.dumps(data, indent=1)
    try:
        (write or _write_text)(temporary, payload)
        reloaded = json.loads(temporary.read_text(encoding="utf-8"))
        if not isinstance(reloaded, dict) or not all(isinstance(value, dict) for value in reloaded.values()):
            raise ValueError("the state is not a mapping of PR records")
        if reloaded != data:
            raise ValueError("the file on disk is not the proposed state")
    except BaseException:  # a failed write or a failed validation: the original state stays as it was
        temporary.unlink(missing_ok=True)
        raise
    for attempt in range(20):
        try:
            os.replace(temporary, path)  # on Windows a reader that has the file open for an instant makes this fail: retry
            return
        except PermissionError:
            if attempt == 19:
                temporary.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def backup_state(path: Path, home: Path) -> Path:
    """Keep the state the recovery replaces, so the owner can put it back."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    target = home / f"{path.name}.bak-{stamp}"
    counter = 1
    while target.exists():
        target = home / f"{path.name}.bak-{stamp}-{counter}"
        counter += 1
    shutil.copy2(path, target)
    return target


# --- the gate home and the installed service --------------------------------------------------------------------------

def startup_entry() -> Optional[Path]:
    """The logon entry the installed service starts (``cosmos setup`` writes it)."""
    from tools import cosmos_gate_service as service
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / service.STARTUP_NAME


def persistent_gate_home() -> Optional[str]:
    """The ``COSMOS_GATE_HOME`` the installed service inherits at logon: the user's own environment variable."""
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, "COSMOS_GATE_HOME")
            return str(value)
    except (OSError, ImportError):
        return None


def service_report(home: Path) -> dict[str, Any]:
    """The installed service, as its own files describe it: the pid it recorded when it started, and whether that pid
    is alive.

    This is a recorded-PID liveness check, not proof that the gate service is running: the pid file holds the pid the
    service wrote when it started, and the check says whether that pid is still there (a pid can be reused by another
    process)."""
    from tools import cosmos_gate_service as service
    pid_file = home / service.PID_FILE
    recorded: dict[str, Any] = {}
    if pid_file.is_file():
        try:
            recorded = json.loads(pid_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            recorded = {}
    pid = recorded.get("pid")
    alive = bool(isinstance(pid, int) and subprocess.is_alive(pid))
    return {"pid_file": str(pid_file), "recorded_pid": pid, "alive": alive, "started": recorded.get("started"),
            "note": "a recorded-PID liveness check: the pid file records the pid the service wrote when it started; it "
                    "says whether that pid is alive, not that the gate service is running"}


def confirm_gate_home(home: Path, persistent: Optional[str] = None) -> dict[str, Any]:
    """The absolute gate home this run edits, and how it stands against the installed service.

    The service writes its own pid file and its round record into the gate home it uses, so those files are the proof
    that the home shown here is the one the installed service works in. The user's own ``COSMOS_GATE_HOME`` (which the
    logon entry inherits) must not point somewhere else: then the service would be running against another home and
    this recovery would edit a state file nobody reads.

    ``persistent`` overrides the user's environment variable; the self-test passes an empty string, because its
    throwaway home is not the service's home and must not be refused for that."""
    if persistent is None:
        persistent = persistent_gate_home()
    home = home.expanduser().resolve()
    entry = startup_entry()
    installed = bool(entry and entry.is_file())
    notes: list[str] = []
    matches = True
    if persistent:
        other = Path(persistent).expanduser().resolve()
        if other != home:
            matches = False
            notes.append(f"the user's own COSMOS_GATE_HOME is {other}, not {home}: the installed service would use that "
                         f"home, so a recovery here would edit a state file the service does not read")
    service_files = [str(home / "service.json"), str(home / "serve-status.json")]
    present = [path for path in service_files if Path(path).is_file()]
    if not present:
        notes.append("the service has written no pid file and no round record in this home")
    elif len(present) < len(service_files):
        notes.append("the service has not written a round record in this home yet")
    return {"home": str(home), "matches_installed_service": matches, "installed": installed,
            "startup_entry": str(entry) if entry else None, "service_files": present, "notes": notes}


# --- the recovery ----------------------------------------------------------------------------------------------------

def requeue(home: Path, repo: str, numbers: list[int], *, wait_s: float = DEFAULT_WAIT_S,
            write: Optional[Callable[[Path, str], None]] = None, persistent: Optional[str] = None) -> dict[str, Any]:
    """Forget what the gate judged about these PRs, so the next round judges their heads again.

    Returns the report the gate's own re-queue prints, with the facts of this recovery beside it."""
    if not numbers:
        raise Refusal("no PR number was given")
    if len(numbers) > MAX_RECORDS:
        raise Refusal(f"a recovery covers at most {MAX_RECORDS} records; {len(numbers)} were given")
    refuse_if_heavy()
    confirmation = confirm_gate_home(home, persistent)
    if not confirmation["matches_installed_service"]:
        raise Refusal("the gate home does not stand against the installed service: " + "; ".join(confirmation["notes"]))
    path = home / STATE_FILE
    with locked(home, wait_s) as lock:
        try:
            state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except json.JSONDecodeError as exc:
            raise Refusal(f"the gate's state is not readable ({exc}); a recovery would overwrite it") from exc
        if not isinstance(state, dict):
            raise Refusal("the gate's state is not a mapping of PR records; a recovery would overwrite it")
        proposed = dict(state)
        removed: list[str] = []
        for number in numbers:
            for key in (f"{repo}#{number}", f"draft:{repo}#{number}"):
                if proposed.pop(key, None) is not None:
                    removed.append(key)
        backup = backup_state(path, home) if path.is_file() else None
        write_state_atomically(path, proposed, write=write)
    return {"requeued": {"repo": repo, "pr": numbers, "removed": removed},
            "gate_home": confirmation,
            "backup": str(backup) if backup else None,
            "lock": lock,
            "service": service_report(home)}


# --- the self-test (a throwaway gate home only) -----------------------------------------------------------------------

def selftest() -> int:
    """Prove the recovery's safety behaviour on a throwaway gate home. Nothing of the owner's is touched: every path in
    here is inside the temporary folder."""
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, passed: bool, detail: str = "") -> None:
        checks.append((name, passed, detail))

    temp = Path(tempfile.mkdtemp(prefix="requeue-selftest-"))
    try:
        home = temp / "home"
        home.mkdir()
        path = home / STATE_FILE
        state = {f"{REPO}#390": {"sha": "390aaa", "verdict": "failure"},
                 f"{REPO}#392": {"sha": "392aaa", "verdict": "failure"},
                 f"{REPO}#394": {"sha": "394aaa", "verdict": "failure"},
                 f"{REPO}#395": {"sha": "395aaa", "verdict": "failure"},
                 f"draft:{REPO}#398": {"sha": "d398", "verdict": "success"}}
        original = json.dumps(state, indent=1)
        path.write_text(original, encoding="utf-8")

        def unchanged() -> bool:
            return path.read_text(encoding="utf-8") == original

        # 1. a heavy job refuses the recovery (the heavy-job lock would be bypassed)
        os.environ[fast.HEAVY_ENV] = "gate service round"
        try:
            requeue(home, REPO, [392], wait_s=1.0, persistent="")
            check("a heavy job refuses the recovery", False, "the recovery ran inside a heavy job")
        except Refusal as exc:
            check("a heavy job refuses the recovery", "heavy-job lock" in str(exc), str(exc))
        finally:
            os.environ.pop(fast.HEAVY_ENV, None)
        check("a refused recovery leaves the state untouched", unchanged())

        # 2. a busy machine refuses the recovery (a gate round holds the heavy-job lock)
        holder = ("import sys, time; from pathlib import Path; from tools import cosmos_gate_fast as f; "
                  "ctx = f.heavy_job('gate service round', Path(sys.argv[1])); ctx.__enter__(); print('held', flush=True); "
                  "time.sleep(30); ctx.__exit__(None, None, None)")
        child = subprocess.Popen([sys.executable, "-c", holder, str(home)], stdout=subprocess.PIPE, text=True,
                                 env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
        try:
            held = child.stdout.readline().strip()
            try:
                requeue(home, REPO, [392], wait_s=1.0, persistent="")
                check("a busy machine refuses the recovery", False, f"the recovery ran while the lock was held ({held})")
            except Refusal as exc:
                check("a busy machine refuses the recovery", "busy" in str(exc), str(exc))
            check("a refused recovery leaves the state untouched", unchanged())
        finally:
            child.kill()
            child.wait(timeout=30)
            child.stdout.close()

        # 3. a failed temporary write leaves the state untouched
        def failing_write(_path: Path, _payload: str) -> None:
            raise OSError("the temporary file could not be written")
        try:
            requeue(home, REPO, [392], wait_s=1.0, write=failing_write, persistent="")
            check("a failed write leaves the state untouched", False, "the recovery reported success")
        except OSError:
            check("a failed write leaves the state untouched", unchanged())
        check("a failed write leaves no temporary file behind",
              not list(home.glob(f"{STATE_FILE}.*.tmp")), str(list(home.glob(f'{STATE_FILE}.*.tmp'))))

        # 4. a failed validation leaves the state untouched
        def invalid_write(target: Path, _payload: str) -> None:
            target.write_text("{ this is not the state", encoding="utf-8")
        try:
            requeue(home, REPO, [392], wait_s=1.0, write=invalid_write, persistent="")
            check("a failed validation leaves the state untouched", False, "the recovery reported success")
        except ValueError:
            check("a failed validation leaves the state untouched", unchanged())
        check("a failed validation leaves no temporary file behind",
              not list(home.glob(f"{STATE_FILE}.*.tmp")), str(list(home.glob(f'{STATE_FILE}.*.tmp'))))

        # 5. a gate home that is not the installed service's is refused
        other = temp / "other-home"
        other.mkdir()
        try:
            requeue(home, REPO, [392], wait_s=1.0, persistent=str(other))
            check("a gate home that is not the service's is refused", False, "the recovery ran against another home")
        except Refusal as exc:
            check("a gate home that is not the service's is refused", "installed service" in str(exc), str(exc))

        # 6. a fourth record is refused (the scope of one recovery is three records)
        try:
            requeue(home, REPO, [392, 394, 395, 397], wait_s=1.0, persistent="")
            check("a fourth record is refused", False, "the recovery took four records")
        except Refusal as exc:
            check("a fourth record is refused", "at most" in str(exc), str(exc))

        # 7. the recovery itself: three records re-queued, the others kept, the backup kept
        report = requeue(home, REPO, [392, 394, 395], wait_s=1.0, persistent="")
        after = json.loads(path.read_text(encoding="utf-8"))
        check("three records are re-queued", report["requeued"]["removed"] ==
              [f"{REPO}#392", f"{REPO}#394", f"{REPO}#395"], str(report["requeued"]["removed"]))
        check("the other records are kept", sorted(after) == [f"{REPO}#390", f"draft:{REPO}#398"], str(sorted(after)))
        backup = Path(report["backup"]) if report["backup"] else None
        check("the backup of the replaced state is kept",
              bool(backup and backup.is_file() and backup.read_text(encoding="utf-8") == original),
              str(backup))
        check("the state is still a readable mapping of PR records",
              all(isinstance(value, dict) for value in after.values()), str(after))
    finally:
        shutil.rmtree(temp, ignore_errors=True)

    failed = 0
    for name, passed, detail in checks:
        print(f"{'PASS' if passed else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not passed else ""))
        failed += 0 if passed else 1
    print(f"{len(checks) - failed} passed, {failed} failed")
    return 1 if failed else 0


# --- the command -----------------------------------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Re-queue PRs in the merge gate's state (the owner's recovery).")
    parser.add_argument("prs", nargs="*", type=int, help=f"the PR numbers to re-queue (at most {MAX_RECORDS})")
    parser.add_argument("--repo", default=REPO, help="the repository the PRs live in")
    parser.add_argument("--home", default=None, help="the gate home (default: the gate's own)")
    parser.add_argument("--wait-seconds", type=float, default=DEFAULT_WAIT_S,
                        help="how long to wait for the gate's locks before giving up")
    parser.add_argument("--selftest", action="store_true", help="prove the safety behaviour on a throwaway gate home")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    home = Path(args.home) if args.home else gate.gate_home()
    try:
        report = requeue(home, args.repo, args.prs, wait_s=args.wait_seconds)
    except Refusal as exc:
        print(json.dumps({"refused": str(exc)}))
        return 2
    except OSError as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}", "state": "the original state was not changed"}))
        return 3
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
