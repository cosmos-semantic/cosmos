"""Regression guards for the SessionStart binding hook (W0.5.04, decision D3).

Audit A1/A2: Cosmos presented only a static, stale doorway; agents started work
without the current task, open obligations, uncommitted state or pending
decisions, and nothing announced when binding failed.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_session_start as session

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "cosmos_session_start.py"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True, timeout=60).stdout.strip()


# The detached LC1.18 capability-refresh child (SessionStart's --refresh-async,
# and the grandchild it spawns for the actual probe run) inherits the open
# ``.cosmos/health/*-refresh-async.out`` handle under the test's TEMP fixture
# root and holds it until it exits, so TemporaryDirectory cleanup on Windows
# dies with ``PermissionError [WinError 32]``. The child also keeps the fixture
# root as its CWD after releasing those handles, and Windows refuses to rmdir a
# directory that is any live process's working directory — so teardown waits on
# BOTH the handles (unlink probe below) and the child PROCESS itself (pid
# recorded by the spawn plumbing, polled via tasklist), then removes the dir
# with a bounded retry.
REFRESH_OUT_FILES = (
    Path(".cosmos") / "health" / "session-start-refresh-async.out",
    Path(".cosmos") / "health" / "refresh-async.out",
)
# The spawn plumbing's durable PID record: ``start_capability_refresh``'s
# detached child writes ``{"event": "spawned", "pid": <pid>}`` into this file
# inside the fixture root before it starts its probe run
# (cosmos_capability_health.record_refresh). The session-start module discards
# the Popen object from ``_spawn_detached`` (and ``subprocess._active`` is
# None on Windows), so this record is the only child PID teardown can obtain.
REFRESH_LOG_RELATIVE = Path(".cosmos") / "health" / "refresh-log.jsonl"
# The child is bounded (21 probes x 15s hard cap; ~39-47s typical), so this is
# a safety net, not the expected wait: the loop returns the moment the child
# releases its handle. One shared deadline bounds the whole process wait (file
# handles + child pids) at <=120s total.
REFRESH_CHILD_TIMEOUT_SECONDS = 120.0
# Belt-and-braces (step 2): after the process wait, retry removing the temp
# dir for at most this long (small backoff), failing with a message that names
# the dir. It runs only once every recorded child was waited for, so the retry
# can never mask a still-running child (step 1 already bounded it).
RMTREE_RETRY_SECONDS = 10.0
RMTREE_RETRY_BACKOFF_SECONDS = 0.2


def _detached_refresh_pids(root: Path) -> list[int]:
    """PIDs of detached capability-refresh children recorded by the spawn plumbing.

    Read AFTER the handle wait: the direct child records the pid before it
    exits, so by then the record is stable whenever a child was spawned at
    all. A missing or malformed log simply yields no PIDs (nothing to wait
    for beyond the handle probe).
    """
    pids: list[int] = []
    try:
        lines = (root / REFRESH_LOG_RELATIVE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return pids  # no spawn recorded (yet): nothing extra to wait for
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("event") == "spawned" and isinstance(entry.get("pid"), int):
            pids.append(entry["pid"])
    return pids


def _process_running(pid: int) -> bool:
    """True while OS process `pid` exists (Windows-portable tasklist probe).

    ``tasklist /FI "PID eq N" /NH`` prints exactly one row containing the bare
    pid when the process is alive and an INFO line (no digits) when nothing
    matches. An empty result or ANY check failure (tool missing, timeout,
    unexpected output) counts as "not running", so a broken probe can never
    extend the wait — the wait is bounded by the caller's deadline regardless.
    """
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    if not out.strip() or b"No tasks" in out:
        return False
    return str(pid).encode() in out.split()


def _make_writable(root: Path) -> None:
    """Best-effort: clear read-only bits (git loose objects) so rmtree can unlink."""
    for dirpath, _dirnames, filenames in os.walk(root, onerror=lambda e: None):
        for path in (dirpath, *(os.path.join(dirpath, name) for name in filenames)):
            try:
                os.chmod(path, stat.S_IWRITE)
            except OSError:
                pass


def _remove_fixture_dir(root: Path) -> None:
    """Belt-and-braces teardown: bounded retry-rmtree of the fixture dir.

    Read-only entries are reset before each retry and a still-locked dir
    (straggler holding it as CWD) is retried with a small backoff for
    <=RMTREE_RETRY_SECONDS; the final failure names the dir. This runs only
    after every recorded child process was waited for, so the retry can never
    mask a still-running child.
    """
    deadline = time.monotonic() + RMTREE_RETRY_SECONDS
    last: OSError | None = None
    while True:
        try:
            shutil.rmtree(root)
            return
        except FileNotFoundError:
            return  # already gone: teardown target satisfied
        except OSError as exc:
            last = exc
            if isinstance(exc, PermissionError):
                _make_writable(root)  # clear read-only bits (git loose objects) before retrying
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"temp fixture dir still not removable after process wait + "
                f"{RMTREE_RETRY_SECONDS:.0f}s of retries: {root} "
                f"({type(last).__name__}: {last}) — every recorded refresh child was "
                "waited for, so this is an untracked straggler holding the dir as its "
                "CWD or an open handle: surfaced, not masked"
            ) from last
        time.sleep(RMTREE_RETRY_BACKOFF_SECONDS)


def _reap_detached_refresh(root: Path, timeout: float = REFRESH_CHILD_TIMEOUT_SECONDS) -> None:
    """Wait for the detached capability-refresh child to release `root`, then remove it.

    Root-cause fix, not a retry mask — three bounded layers (layers 1a+1b
    share one <=timeout deadline, layer 2 has its own <=10s budget):

    1a. handle release: a successful delete of the ``.out`` files proves every
        handle on them is closed, which only happens once the children that
        inherited them have exited (probe pattern adapted from
        ``test_assurance_spine_c2._reap_out_file``);
    1b. process exit: the spawn plumbing records the detached child's pid in
        ``refresh-log.jsonl``; wait for that process itself to be gone
        (tasklist; any check failure counts as exited) — a child that closed
        its stdio files yet kept the fixture root as its CWD passes 1a while
        still breaking the removal, since Windows refuses to rmdir another
        process's working directory;
    2. bounded retry-rmtree (``_remove_fixture_dir``): a beat-late straggler
        gets a short backoff window instead of failing
        ``TemporaryDirectory.cleanup`` with a raw PermissionError — and since
        it only runs after 1, it can never mask a still-running child.

    When no child was spawned there are no files, no pids and nothing held:
    each layer returns immediately.
    """
    outputs = [root / rel for rel in REFRESH_OUT_FILES]
    deadline = time.monotonic() + timeout
    # 1a) handle wait: the child must let go of every .out handle.
    while True:
        held = []
        for out in outputs:
            try:
                out.unlink(missing_ok=True)
            except OSError:
                held.append(out)
        if not held:
            break
        if time.monotonic() >= deadline:
            raise AssertionError(
                "detached capability-refresh child still holds "
                + ", ".join(str(p) for p in held)
                + f" after {timeout:.0f}s; the child is bounded (~47s typical, 21 probes x 15s "
                "hard cap) so exceeding this bound is a hang to surface, not to mask"
            )
        time.sleep(0.2)
    # 1b) process wait: the child itself, not just the handles it inherited.
    for pid in _detached_refresh_pids(root):
        while _process_running(pid):
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"detached capability-refresh child (pid {pid}) still running for {root} "
                    f"after {timeout:.0f}s; the child is bounded (~47s typical, 21 probes x 15s "
                    "hard cap) so exceeding this bound is a hang to surface, not to mask"
                )
            time.sleep(0.2)
    # 2) belt-and-braces: bounded retry-rmtree (never masks: children waited above).
    _remove_fixture_dir(root)


def _spawned_families(popen) -> dict[str, list[list[str]]]:
    """Group every recorded ``_spawn_detached`` argv by spawn family (script name)."""
    families: dict[str, list[list[str]]] = {}
    for call in popen.call_args_list:
        argv = list(call[0][0])
        families.setdefault(Path(argv[1]).name, []).append(argv)
    return families


class SessionStartTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-session-start-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # addCleanup is LIFO: registered after tmp.cleanup, this runs FIRST, so
        # the detached refresh child has released the fixture root before rmtree.
        self.addCleanup(_reap_detached_refresh, self.root)
        _git(self.root, "init", "-q")
        self.write("cosmos.environment.json", json.dumps({"environment_id": "cosmos:environment:developer:sample"}))
        self.write("docs/TRACKER.md", "# Tracker\n\n<!-- cosmos:current-task: W2.01 Build the kernel -->\n"
                                      "- [x] W1a.07 Evidence tool\n- [~] W2.01 Build the kernel\n- [!] W0.11 Protect main\n")
        self.write("governance/obligations/sources.json", json.dumps({"schema": "cosmos.obligation-sources/1", "sources": [
            {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]}]}))
        self.write("governance/decisions/DEC-TEST-01.md", "# DEC\n\n**Status:** DRAFT\n")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "init")
        from tools import cosmos_obligations as obl
        obl.sync(self.root)
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "seed obligations")

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def hook(self, payload=None, **kwargs):
        raw = json.dumps(payload if payload is not None else {"session_id": "s-1", "source": "startup", "model": "claude-opus-5"})
        return json.loads(session.handle_hook(self.root, raw, refresh=False, **kwargs))

    def test_binding_is_injected_with_live_state(self):
        self.write("scratch.txt", "uncommitted\n")
        output = self.hook()
        self.assertEqual(output["hookSpecificOutput"]["hookEventName"], "SessionStart")
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("cosmos:environment:developer:sample", context)
        self.assertIn("Current task: W2.01 Build the kernel", context)
        self.assertIn("1 uncommitted path(s)", context)
        self.assertIn("no upstream", context)
        self.assertIn("3 unresolved", context)
        self.assertIn("1 claimed done but uncertified", context)
        self.assertIn("IN_PROGRESS: OBL-PROGRAM-W2.01", context)
        self.assertIn("WAITING_OPERATOR: OBL-PROGRAM-W0.11", context)
        self.assertIn("1 decision record(s) not attested", context)
        self.assertIn("guard hooks NOT installed", context)
        self.assertIn("World graph STALE vs HEAD (refresh with the navigator)", context)  # no refresh requested
        self.assertNotIn("background refresh started", context)

    def test_branch_audit_degrades_gracefully_without_the_tool_present(self):
        # The scratch project built in setUp() has no tools/ directory, so the
        # tool-presence check must degrade to unavailable rather than raise.
        facts = session.branch_audit_facts(self.root)
        self.assertFalse(facts["available"])
        context = self.hook()["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("Branch audit:", context)  # unavailable sections are omitted, not error-noised

    def test_branch_audit_summary_is_injected_when_available(self):
        from tools import cosmos_branch_audit as ba

        fake_report = {
            "available": True, "default_branch": "main", "fetched": False,
            "stale_days_threshold": 14, "total_remote_branches": 3,
            "merged_stale": [{"branch": "old-merged"}],
            "unmerged_stale": [{"branch": "old-unmerged", "age_days": 40.0}],
            "active": [{"branch": "wip"}],
        }
        with mock.patch.object(session, "branch_audit_facts", return_value=fake_report):
            context = self.hook()["hookSpecificOutput"]["additionalContext"]
        self.assertIn(ba.render_summary(fake_report), context)

    def test_session_start_is_recorded_for_attribution(self):
        self.hook({"session_id": "s-42", "source": "resume", "model": "claude-fable-5-1"})
        events = [json.loads(l) for l in (self.root / session.EVENTS_RELATIVE).read_text(encoding="utf-8").splitlines()]
        self.assertEqual(events[-1]["session_id"], "s-42")
        self.assertEqual(events[-1]["source"], "resume")
        self.assertEqual(events[-1]["model"], "claude-fable-5-1")
        self.assertEqual(events[-1]["harness"], "claude-code")
        self.assertEqual(events[-1]["current_task"], "W2.01 Build the kernel")
        self.assertEqual(events[-1]["sections_failed"], [])

    def test_section_failure_is_visible_not_silent(self):
        with mock.patch.object(session, "obligation_facts", side_effect=RuntimeError("ledger exploded")):
            context = self.hook()["hookSpecificOutput"]["additionalContext"]
        self.assertIn("obligations unavailable: RuntimeError: ledger exploded", context)
        self.assertIn("Current task: W2.01", context)
        events = (self.root / session.EVENTS_RELATIVE).read_text(encoding="utf-8")
        self.assertIn('"obligations"', events)

    def test_total_failure_still_injects_an_explicit_unbound_notice(self):
        with mock.patch.object(session, "collect", side_effect=RuntimeError("boom")):
            output = self.hook()
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Cosmos binding unavailable (RuntimeError: boom)", context)

    def test_malformed_hook_input_is_recorded_and_binding_still_runs(self):
        output = json.loads(session.handle_hook(self.root, "{not json", refresh=False))
        self.assertIn("Current task:", output["hookSpecificOutput"]["additionalContext"])
        self.assertIn("input_error", (self.root / session.EVENTS_RELATIVE).read_text(encoding="utf-8"))

    def test_reserved_device_names_do_not_fake_ancient_changes(self):
        facts = session.working_tree_facts(self.root)
        self.assertIsNone(facts["oldest_change_age"])
        self.write("new.txt", "x\n")
        with mock.patch.object(session.Path, "stat", side_effect=lambda *a, **k: os.stat_result((0,) * 10)):
            self.assertIsNone(session.working_tree_facts(self.root)["oldest_change_age"])

    def test_background_refresh_never_stacks(self):
        # LC1.18: a SessionStart kicks TWO distinct detached refresh families —
        # the pre-existing world-graph refresh (lock-deduped) and the new
        # capability-register --refresh-async refresh — and each must fire
        # exactly once, with its own argv signature; neither may ever stack.
        with mock.patch.object(session, "_spawn_detached") as popen:
            self.assertEqual(session.start_background_refresh(self.root), "background refresh started")
            self.assertEqual(session.start_background_refresh(self.root), "background refresh already running")
            output = json.loads(session.handle_hook(self.root, "{}", refresh=True))
            first = _spawned_families(popen)
            # A second session start on the same root must not stack anything.
            output2 = json.loads(session.handle_hook(self.root, "{}", refresh=True))
            after_second = _spawned_families(popen)

        # Exactly two distinct spawn families, exactly one spawn each.
        self.assertEqual({name: len(argvs) for name, argvs in first.items()},
                         {"cosmos_capability_health.py": 1, "cosmos_developer_world.py": 1})
        # Argv signatures identify which spawn belongs to which family.
        world_argv = first["cosmos_developer_world.py"][0]
        self.assertEqual(Path(world_argv[1]).name, "cosmos_developer_world.py")
        self.assertEqual(world_argv[2:], [str(self.root), "current"])
        cap_argv = first["cosmos_capability_health.py"][0]
        self.assertEqual(Path(cap_argv[1]).name, "cosmos_capability_health.py")
        self.assertEqual(cap_argv[2:], ["--root", str(self.root), "--refresh-async",
                                        "--trigger", "session-start"])

        # Anti-stacking: the world refresh never spawns a second time across two
        # session starts (the lock does its job)...
        self.assertEqual(len(after_second["cosmos_developer_world.py"]), 1,
                         "world background refresh stacked across session starts")
        # ...and the capability refresh fires exactly once per SessionStart
        # (§19: it refreshes *at* SessionStart — one kick per start, never two
        # for one start, never a burst): two session starts -> two spawns.
        self.assertEqual(len(after_second["cosmos_capability_health.py"]), 2,
                         "capability refresh must fire exactly once per SessionStart")

        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("(background refresh already running)", context)
        self.assertIn("refresh spawned (trigger session-start)", context)
        context2 = output2["hookSpecificOutput"]["additionalContext"]
        self.assertIn("(background refresh already running)", context2)

    def test_missing_override_gate_module_is_reported_not_fatal(self):
        ledger = self.root / ".cosmos" / "evidence" / "overrides" / "override-ledger.jsonl"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text("", encoding="utf-8")
        # `from tools import cosmos_override_gate` resolves via the cached attribute on
        # the already-imported `tools` package once any other test in this process has
        # really imported it, bypassing a bare sys.modules[...] = None mock (the import
        # statement never re-enters the import machinery). Drop the cached attribute too
        # so this test simulates "module absent" correctly regardless of run order.
        import tools

        had_attr = hasattr(tools, "cosmos_override_gate")
        saved_attr = getattr(tools, "cosmos_override_gate", None)
        if had_attr:
            delattr(tools, "cosmos_override_gate")
        try:
            with mock.patch.dict(sys.modules, {"tools.cosmos_override_gate": None}):
                facts = session.decision_facts(self.root)
                context = self.hook()["hookSpecificOutput"]["additionalContext"]
        finally:
            if had_attr:
                tools.cosmos_override_gate = saved_attr
        self.assertIsNone(facts["pending_overrides"])
        self.assertIn("Pending decisions: override gate not present", context)

    def test_guard_hooks_are_detected_with_version(self):
        self.write(".claude/settings.local.json", json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": '"py" "C:/Users/x/.cosmos/guard/1.0.1/cosmos_guard.py" hook PreToolUse'}]}]}}))
        self.assertEqual(session.enforcement_facts(self.root), {"guard_hooks": {"PreToolUse": "1.0.1"}, "governed": True})

    def test_ungoverned_session_is_flagged_and_recorded(self):
        # R6: no guard hooks -> session is context-governed-only, recorded for attribution.
        facts = session.enforcement_facts(self.root)
        self.assertFalse(facts["governed"])
        output = self.hook({"session_id": "s-ung", "source": "startup", "model": "codex"})
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("CONTEXT-GOVERNED-ONLY", context)
        ledger = (self.root / session.UNGOVERNED_LEDGER_RELATIVE).read_text(encoding="utf-8")
        self.assertIn("s-ung", ledger)

    def test_install_preserves_other_hooks_and_uninstall_removes_only_its_own(self):
        guard_group = {"matcher": "Bash", "hooks": [{"type": "command", "command": "guard/1.0.1/cosmos_guard.py hook PreToolUse"}]}
        self.write(".claude/settings.local.json", json.dumps({"hooks": {"PreToolUse": [guard_group]}, "other": 1}))
        session.install(self.root)
        session.install(self.root)  # idempotent
        settings = json.loads((self.root / ".claude/settings.local.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["other"], 1)
        self.assertEqual(settings["hooks"]["PreToolUse"], [guard_group])
        self.assertEqual(len(settings["hooks"]["SessionStart"]), 1)
        self.assertIn("cosmos_session_start.py", settings["hooks"]["SessionStart"][0]["hooks"][0]["command"])
        self.assertTrue(session.uninstall(self.root))
        settings = json.loads((self.root / ".claude/settings.local.json").read_text(encoding="utf-8"))
        self.assertNotIn("SessionStart", settings["hooks"])
        self.assertEqual(settings["hooks"]["PreToolUse"], [guard_group])

    # P0.2: merges to main reach every session through the serving plane automatically.
    def write_serving_state(self, home: Path, worktree: Path) -> None:
        base = home / ".cosmos" / "serving"
        base.mkdir(parents=True, exist_ok=True)
        (base / "state.json").write_text(json.dumps({"commit": "a" * 40, "worktree": str(worktree)}), encoding="utf-8")

    def test_serving_copy_starts_one_locked_update(self):
        home = self.root / "home"
        self.write_serving_state(home, REPO_ROOT)  # this module's file lives inside the "serving worktree"
        with mock.patch.object(session, "_spawn_detached") as spawn:
            first = session.start_serving_update(self.root, home=home)
            second = session.start_serving_update(self.root, home=home)
        self.assertEqual(spawn.call_count, 1)
        argv = spawn.call_args[0][0]
        self.assertTrue(argv[1].endswith("cosmos_serving.py"))
        self.assertEqual(argv[2:], ["update", "--project", str(self.root)])
        self.assertIn("update check started", first)
        self.assertIn("update already running", second)

    def test_development_checkout_never_self_updates(self):
        home = self.root / "home"
        self.write_serving_state(home, self.root / "somewhere-else")
        with mock.patch.object(session, "_spawn_detached") as spawn:
            self.assertIsNone(session.start_serving_update(self.root, home=home))
            self.assertIsNone(session.start_serving_update(self.root, home=self.root / "no-home"))
        spawn.assert_not_called()

    def test_serving_status_is_shown_in_the_binding(self):
        with mock.patch.object(session, "start_serving_update", return_value="serving copy abc; update check started"), \
                mock.patch.object(session, "start_background_refresh", return_value="background refresh already running"):
            context = json.loads(session.handle_hook(self.root, "{}", refresh=True))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Serving plane: serving copy abc; update check started", context)

    def test_product_path_hook_invocation(self):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
        env["PYTHONIOENCODING"] = "utf-8"
        started = time.monotonic()
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "hook", "--root", str(self.root), "--no-refresh"],
            input=json.dumps({"session_id": "s-p", "source": "compact"}), cwd=tempfile.gettempdir(),
            env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        output = json.loads(completed.stdout)
        self.assertIn("SessionStart: compact", output["hookSpecificOutput"]["additionalContext"])
        self.assertLess(time.monotonic() - started, session.HOOK_TIMEOUT_SECONDS)

    def test_backlog_brief_and_continuity_anchor_ignore_stale_tracker_marker(self):
        from tools import cosmos_next as nxt

        claims = Path(tempfile.mkdtemp(prefix="cosmos-ss-claims-"))
        self.addCleanup(shutil.rmtree, claims, True)
        self.write("docs/plans/2026-09-16-ASSURANCE-KERNEL-TRACKER.md",
                   "# Tracker\n\n<!-- cosmos:current-task: FOUR-WAVE PLAN ACTIVE stale -->\n")
        self.write("docs/backlog.json", json.dumps({
            "schema": "cosmos.backlog/1",
            "items": [{"id": "F-099", "kind": "feature", "status": "open", "title": "Generated session brief",
                       "now_possible": "Agents see F-099 automatically", "proof": "python -m unittest runtime.tests.test_f099"}],
        }))
        with mock.patch.dict(os.environ, {nxt.HOME_ENV: str(claims)}):
            ctx = self.hook()["hookSpecificOutput"]["additionalContext"]
            anchor, _ = session.continuity_anchor(self.root)
        self.assertIn("Current task: F-099 — Generated session brief", ctx)
        self.assertIn("Now possible: Agents see F-099 automatically", ctx)
        self.assertIn("Proof: python -m unittest runtime.tests.test_f099", ctx)
        self.assertNotIn("FOUR-WAVE PLAN ACTIVE", ctx)
        self.assertIn("F-099 — Generated session brief", anchor)
        self.assertNotIn("FOUR-WAVE PLAN ACTIVE", anchor)


if __name__ == "__main__":
    unittest.main()
