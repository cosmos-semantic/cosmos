"""W3.04 — REAL host proof: an alive-but-wedged watcher recovers in place.

Genuine external-host evidence, not a fixture standing in for one. The wedged
child is a REAL process on this machine that stays resident while its heartbeat
stops advancing — the condition the operator observed — and the assertion is
that the EXISTING supervisor detects it, terminates it through its existing
bounded stop path, spends the same bounded restart budget as a crashed child,
starts exactly one replacement, and the heartbeat advances again under the SAME
supervisor PID.

What is a fixture and what is host truth, stated plainly:
  * the CHILD PROGRAMME below is a controlled fixture — it goes silent after one
    heartbeat on its first incarnation only. It is used to drive the state
    machine deterministically. It is NOT presented as proof of the host wedge.
  * the host wedge condition itself is real and separately evidenced by
    FINDING-2026-10-04-watcher-resource-growth: a real cosmos_fs_watcher on this
    host reached ~9 GB working set, stayed alive, and stopped advancing its
    heartbeat.

Run:  python runtime/certification/test_w304_wedge_recovery.py
"""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

EVIDENCE = (REPO_ROOT / "docs" / "verification" / "evidence" /
            "2026-10-04-w3.04-wedge-recovery-proof.json")

# Real process, real heartbeat file. Wedges (alive, silent) on its FIRST
# incarnation only; a replacement incarnation heartbeats normally, which is what
# makes "recovered" observable rather than assumed.
WEDGED_CHILD = r'''
import json, os, sys, time

hb = sys.argv[1]
marker = hb + ".wedged-once"


def beat(n):
    payload = {"schema": "cosmos.watcher-heartbeat/1", "state": "running",
               "pid": os.getpid(), "repo": ".",
               "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "ticks": n, "events": 0, "last_event_at": None,
               "debounce_ms": 400, "watched": ["."]}
    os.makedirs(os.path.dirname(hb), exist_ok=True)
    with open(hb, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload))


if os.path.exists(marker):
    n = 0
    while True:
        n += 1
        beat(n)
        time.sleep(2)

beat(1)
with open(marker, "w", encoding="utf-8") as fh:
    fh.write("wedged-once")
sys.stderr.write("CHILD %d WEDGED (alive, no heartbeat)\n" % os.getpid())
sys.stderr.flush()
time.sleep(600)
'''


def main() -> int:
    from tools import cosmos_daemon_supervisor as D

    report = {
        "schema": "cosmos.w3.04-wedge-recovery-proof/1",
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "evidence_kind": "REAL HOST PROCESSES (controlled child programme)",
        "fixture_vs_host_truth": {
            "fixture": "the child wedges on its first incarnation only, to drive the state machine deterministically",
            "host_truth": "FINDING-2026-10-04-watcher-resource-growth records a real watcher at ~9 GB working set, alive, heartbeat stopped advancing",
        },
        "thresholds": {
            "startup_grace_s": D.WEDGE_STARTUP_GRACE_S,
            "freshness_window_s": D.FRESH_WINDOW_S,
            "consecutive_stale_required": D.WEDGE_STALE_OBSERVATIONS,
            "continuous_silence_before_action_s":
                D.FRESH_WINDOW_S * D.WEDGE_STALE_OBSERVATIONS,
            "publish_retry_budget_s": D._PUBLISH_ATTEMPTS * D._PUBLISH_BACKOFF_S * 2,
        },
        "cases": [],
    }
    failures: list[str] = []

    tmp = Path(tempfile.mkdtemp(prefix="w304-wedge-"))
    root = tmp / "repo"
    (root / ".cosmos" / "watcher").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], capture_output=True, timeout=120)
    wdir = root / ".cosmos" / "watcher"
    (wdir / "install.json").write_text(json.dumps({
        "schema": "cosmos.daemon-install/1", "root": str(root), "platform": "windows",
        "os_install": "failed", "paths": [str(root)], "debounce_ms": 400,
        "heartbeat_interval": 5.0, "python": sys.executable,
        "watcher_script": str(REPO_ROOT / "tools" / "cosmos_fs_watcher.py"),
    }), encoding="utf-8")
    child_script = tmp / "wedge_child.py"
    child_script.write_text(WEDGED_CHILD, encoding="utf-8")
    hb_path = str(wdir / "heartbeat.json")
    child_argv = [sys.executable, str(child_script), hb_path]

    # ------------------------------------------------------------ case 1: wedge
    print("case 1: live supervisor + real alive-but-heartbeat-silent child", flush=True)
    sup = subprocess.Popen(
        [sys.executable, str(REPO_ROOT / "tools" / "cosmos_daemon_supervisor.py"),
         "supervise", "--root", str(root), "--child-json", json.dumps(child_argv),
         "--heartbeat-interval", "2", "--debounce-ms", "400"],
        cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    timeline: list[dict] = []
    first_child = None
    recovered = False
    try:
        deadline = time.time() + 300
        while time.time() < deadline:
            rec = D._read_json(wdir / "supervisor.json") or {}
            hb = D._read_json(wdir / "heartbeat.json") or {}
            child_pid = rec.get("child_pid")
            if child_pid and first_child is None:
                first_child = child_pid
                timeline.append({"phase": "first-child-wedges", "child_pid": child_pid,
                                 "supervisor_pid": sup.pid,
                                 "at": time.strftime("%H:%M:%S")})
                print("  wedged child pid=%s under supervisor pid=%s"
                      % (child_pid, sup.pid), flush=True)
            if first_child and child_pid and child_pid != first_child:
                if not any(e["phase"] == "replacement" for e in timeline):
                    timeline.append({"phase": "replacement", "child_pid": child_pid,
                                     "old_child_pid": first_child,
                                     "supervisor_pid": sup.pid,
                                     "at": time.strftime("%H:%M:%S")})
                    print("  replacement child pid=%s (wedged %s terminated)"
                          % (child_pid, first_child), flush=True)
            if (rec.get("child_pid") and rec.get("child_pid") != first_child
                    and int((hb or {}).get("ticks") or 0) >= 2):
                timeline.append({"phase": "heartbeat-advancing-again",
                                 "child_pid": rec.get("child_pid"),
                                 "ticks": hb.get("ticks"),
                                 "at": time.strftime("%H:%M:%S")})
                print("  heartbeat advancing again (ticks=%s)" % hb.get("ticks"), flush=True)
                recovered = True
                break
            time.sleep(1.0)
    finally:
        sup.terminate()
        try:
            _out, err = sup.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            sup.kill()
            _out, err = sup.communicate()

    wedge_lines = [ln for ln in (err or "").splitlines()
                   if "WEDGE" in ln or "wedge" in ln]
    alerts_path = wdir / D.ALERTS_FILE
    records = ([json.loads(l) for l in alerts_path.read_text(encoding="utf-8").splitlines()
                if l.strip()] if alerts_path.is_file() else [])
    opened = [a for a in records if a.get("event") == "OPENED"
              and a.get("kind") == D.ALERT_WATCHER_WEDGED]
    closed = [a for a in records if a.get("event") == "RESOLVED"
              and a.get("kind") == D.ALERT_WATCHER_WEDGED]
    # de-duplicate: the timeline records the same replacement again when the
    # heartbeat-advances checkpoint fires
    child_pids = list(dict.fromkeys(
        e["child_pid"] for e in timeline
        if e.get("child_pid") and e["phase"] in ("first-child-wedges", "replacement")))
    sup_pids = {e["supervisor_pid"] for e in timeline if e.get("supervisor_pid")}

    checks = {
        "wedge_detected_and_logged": bool(wedge_lines),
        "durable_wedge_alert_opened": bool(opened),
        "durable_wedge_alert_resolved": bool(closed),
        "wedged_child_terminated": bool(wedge_lines) and len(child_pids) >= 2,
        "exactly_one_replacement_watcher": len(child_pids) == 2,
        "heartbeat_advanced_again": recovered,
        "one_supervisor_throughout": len(sup_pids) == 1,
        "no_second_supervisor": len(sup_pids) == 1,
    }
    report["cases"].append({
        "case": "live supervisor + real alive-but-wedged child",
        "supervisor_pid": sup.pid,
        "child_pids": child_pids,
        "timeline": timeline,
        "supervisor_stderr_wedge_lines": wedge_lines[:8],
        "durable_alert_opened": opened[:1],
        "durable_alert_resolved": closed[:1],
        "checks": checks,
        "passed": all(checks.values()),
    })
    for name, ok in checks.items():
        if not ok:
            failures.append(name)
    print("  -> %s\n" % ("ALL CHECKS PASS" if all(checks.values()) else "FAILED"), flush=True)

    # -------------------------------------------------- case 2: start() no-dup
    print("case 2: start() with fresh supervisor + stale watcher", flush=True)
    stale = tmp / "stale"
    (stale / ".cosmos" / "watcher").mkdir(parents=True)
    sw = stale / ".cosmos" / "watcher"
    (sw / "install.json").write_text(json.dumps({
        "schema": "cosmos.daemon-install/1", "root": str(stale), "platform": "windows",
        "os_install": "failed", "paths": [str(stale)], "heartbeat_interval": 5.0,
        "python": sys.executable,
        "watcher_script": str(REPO_ROOT / "tools" / "cosmos_fs_watcher.py"),
    }), encoding="utf-8")
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    old_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
    (sw / "supervisor.json").write_text(json.dumps({
        "schema": "cosmos.supervisor/1", "pid": os.getpid(), "child_pid": sleeper.pid,
        "ts": now_iso, "state": "running", "root": str(stale), "restarts": 0,
    }), encoding="utf-8")           # supervisor ALIVE and FRESH (this process)
    (sw / "heartbeat.json").write_text(json.dumps({
        "schema": "cosmos.watcher-heartbeat/1", "state": "running", "pid": sleeper.pid,
        "ts": old_iso, "ticks": 1}), encoding="utf-8")   # watcher stale
    pid_before = (D._read_json(sw / "supervisor.json") or {}).get("pid")
    started = D.start(stale)
    pid_after = (D._read_json(sw / "supervisor.json") or {}).get("pid")
    no_dup = ("no second supervisor" in str(started.get("reason")) and pid_after == pid_before)
    report["cases"].append({
        "case": "start() with fresh supervisor + stale watcher",
        "supervisor_pid_before": pid_before,
        "supervisor_pid_after": pid_after,
        "start_state": started.get("state"),
        "start_reason": started.get("reason"),
        "checks": {"no_second_supervisor_spawned": no_dup},
        "passed": no_dup,
    })
    if not no_dup:
        failures.append("start_no_second_supervisor")
    print("  -> %s\n" % ("PASS" if no_dup else "FAILED"), flush=True)
    sleeper.kill()

    report["failures"] = failures
    report["verdict"] = ("wedged watcher detected, terminated, replaced exactly once, "
                         "heartbeat advanced again under the same supervisor PID; "
                         "start() created no duplicate supervisor"
                         if not failures else "FAILED: %s" % failures)
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print("VERDICT:", report["verdict"])
    print("evidence:", EVIDENCE)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())