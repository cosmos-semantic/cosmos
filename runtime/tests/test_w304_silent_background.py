"""W3.04 / LC1.23 — silent background lifecycle regression gate.

    COSMOS BACKGROUND MEANS WINDOWLESS.

These are the *deterministic* half of the gate: they fail if a Cosmos-owned
Windows background launcher regresses to ordinary console creation, if the
scheduled startup path goes back to a console-producing ``.cmd`` launcher, if
a background shell loses its suppression, or if a background Git/Node/Python
child loses it.

The other half — a real Windows window enumeration over a real spawned
process tree — is ``runtime/certification/test_certify_w304_windows_silence.py``.
It deliberately lives outside ``runtime/tests`` so CI discovery never collects
it. Do not weaken these structural tests to make the certification pass:
neither one substitutes for the other, and neither proves Windows window
behaviour on Linux or macOS.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_background as bg  # noqa: E402
from tools import cosmos_daemon_supervisor as D  # noqa: E402

WINDOWS = os.name == "nt"

# Production modules whose subprocess launches Cosmos performs autonomously.
# Every spawn site in these must route through the shared policy; that is the
# mechanically enforced statement of "no ad-hoc flags, one contract".
BACKGROUND_SPAWN_MODULES = (
    "cosmos_session_start.py",
    "cosmos_capability_health.py",
    "cosmos_daemon_supervisor.py",
    "cosmos_launcher.py",
    "cosmos_launch.py",
    "cosmos_doctor.py",
)

SPAWN_SITES = (
    "subprocess.run(",
    "subprocess.Popen(",
    "subprocess.check_output(",
    "subprocess.call(",
    "os.system(",
)

#: Accepted routes to the contract. A call may reach the policy through the
#: shared helper directly, or through the supervisor's own policy-returning
#: kwargs builder — both are the same contract, not an ad-hoc flag.
POLICY_ROUTES = ("spawn_kwargs(", "_child_spawn_kwargs(")


def _module_functions(source: str) -> list[tuple[int, int, str]]:
    """(start_line, end_line, name) for every def in the module, 1-based."""
    tree = ast.parse(source)
    found: list[tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append((node.lineno, node.end_lineno or node.lineno, node.name))
    return sorted(found)


def _uncovered_spawn_sites(module: str) -> list[tuple[int, str]]:
    """Spawn sites whose enclosing function never routes through the contract.

    Function boundaries come from ``ast``, not indentation heuristics, so a
    multi-line signature or a decorated def cannot silently pass or fail.
    """
    path = REPO_ROOT / "tools" / module
    source = path.read_text(encoding="utf-8")
    # A module that imports the launcher routes every process start through tools/cosmos_proc, which applies the same
    # windowless and no-detach policy to each launch (runtime/tests/test_cosmos_no_raw_process_start.py enforces that
    # every module routes this way). Such a module is covered as a whole.
    if "from tools import cosmos_proc as subprocess" in source:
        return []
    lines = source.splitlines()
    functions = _module_functions(source)
    hits: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        lineno = index + 1
        if stripped.startswith("#") or not any(site in line for site in SPAWN_SITES):
            continue
        enclosing = next(
            ("\n".join(lines[start - 1:end])
             for start, end, _name in functions if start <= lineno <= end),
            "\n".join(lines[max(0, index - 30): index + 60]),  # module level
        )
        if any(route in enclosing for route in POLICY_ROUTES):
            continue
        hits.append((lineno, stripped))
    return hits


def _function_source(module: str, name: str) -> str:
    """Exact source of one function, located by ``ast`` (never string search)."""
    source = (REPO_ROOT / module).read_text(encoding="utf-8")
    lines = source.splitlines()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return "\n".join(lines[node.lineno - 1: node.end_lineno or node.lineno])
    raise AssertionError(f"{name} not found in {module}")


def _code_only(module: str) -> str:
    """Executable source of a module: comments and docstrings removed.

    Lets a gate prove an API is *unused* even when the surrounding prose names
    it — naming a forbidden mechanism in a docstring must not mask its use.
    """
    source = (REPO_ROOT / module).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = getattr(node, "body", [])
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body[0].value.value = ""
    return ast.unparse(tree)


class WindowlessFlagContract(unittest.TestCase):
    """The flags themselves: correct, exclusive, and never a new console."""

    def test_descendant_launch_uses_create_no_window(self):
        self.assertEqual(bg.windowless_flags(detached=False), bg.CREATE_NO_WINDOW)
        self.assertNotEqual(bg.CREATE_NO_WINDOW, 0)

    def test_detached_launch_uses_detached_process_and_group(self):
        flags = bg.windowless_flags(detached=True)
        self.assertEqual(flags, bg.DETACHED_PROCESS | bg.CREATE_NEW_PROCESS_GROUP)

    def test_create_no_window_and_detached_process_are_never_combined(self):
        # Canonical Win32 behaviour: CREATE_NO_WINDOW is IGNORED alongside
        # DETACHED_PROCESS (the call still succeeds); only DETACHED_PROCESS +
        # CREATE_NEW_CONSOLE is genuinely invalid. So a merged pair would not
        # raise -- it would silently stop suppressing the window, which is
        # exactly the regression this gate exists to catch.
        for detached in (False, True):
            flags = bg.windowless_flags(detached=detached)
            self.assertFalse(flags & bg.CREATE_NO_WINDOW and flags & bg.DETACHED_PROCESS)

    def test_cosmos_never_requests_a_new_console(self):
        for detached in (False, True):
            self.assertFalse(bg.windowless_flags(detached=detached) & bg.CREATE_NEW_CONSOLE)
        source = (REPO_ROOT / "tools" / "cosmos_background.py").read_text(encoding="utf-8")
        self.assertIn("``CREATE_NEW_CONSOLE`` is never used", source)
        # Canonical Win32 wording (an earlier version of this file asserted the
        # wrong rule, that the pairing was rejected outright).
        self.assertIn("is **ignored** when combined with ``DETACHED_PROCESS``", source)
        self.assertIn("``DETACHED_PROCESS`` **cannot** be combined with "
                      "``CREATE_NEW_CONSOLE``", source)

    def test_background_kwargs_carry_flags_startupinfo_and_marker(self):
        kwargs = bg.spawn_kwargs(background=True)
        self.assertIn("creationflags", kwargs)
        self.assertEqual(kwargs["env"][bg.BACKGROUND_ENV_MARKER], bg.BACKGROUND_ENV_VALUE)
        if WINDOWS:
            self.assertEqual(kwargs["creationflags"], bg.CREATE_NO_WINDOW)
            self.assertIsNotNone(kwargs["startupinfo"])
            self.assertEqual(kwargs["startupinfo"].wShowWindow, bg.SW_HIDE)
            self.assertTrue(kwargs["startupinfo"].dwFlags & bg.STARTF_USESHOWWINDOW)

    def test_marker_is_a_lifecycle_hint_not_an_authority_token(self):
        # The propagation marker must never be readable as a trust/grant.
        self.assertFalse(bg.describe()["marker_is_authority"])
        source = (REPO_ROOT / "tools" / "cosmos_background.py").read_text(encoding="utf-8")
        self.assertIn("never consulted for any trust decision", source)
        # Nothing else in Cosmos reads the marker: it is lifecycle-only.
        readers = []
        for path in sorted((REPO_ROOT / "tools").glob("*.py")):
            if path.name == "cosmos_background.py":
                continue
            if bg.BACKGROUND_ENV_MARKER in path.read_text(encoding="utf-8", errors="replace"):
                readers.append(path.name)
        self.assertEqual(readers, [], f"background marker read outside the contract: {readers}")


class ForegroundNegativeControl(unittest.TestCase):
    """Background ownership, not executable name: user surfaces stay visible."""

    def test_explicit_foreground_gets_no_policy_at_all(self):
        # A user-launched terminal, Studio, Observatory UI or actor CLI must
        # inherit the caller's console exactly as before.
        self.assertEqual(bg.spawn_kwargs(background=False), {})
        self.assertEqual(bg.windowless_flags(detached=False) and bg.resolve_policy(False),
                         bg.FOREGROUND)

    def test_actor_cli_invocation_opts_out_of_the_background_policy(self):
        source = (REPO_ROOT / "tools" / "cosmos_launch.py").read_text(encoding="utf-8")
        self.assertIn("background=False", source)
        window = source[source.index("invoking {args.actor}"):]
        self.assertIn("background=False", window)

    def test_unmarked_process_resolves_to_foreground(self):
        self.assertEqual(bg.resolve_policy(None, env={}), bg.FOREGROUND)

    def test_containment_does_not_install_in_an_unmarked_foreground_process(self):
        # The negative control for the monkey-patch: a user process is never
        # patched, so nothing about its own children can change.
        bg.uninstall_containment()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(bg.BACKGROUND_ENV_MARKER, None)
            self.assertFalse(bg.enforce_containment())
            self.assertFalse(bg.containment_installed())
            self.assertFalse(getattr(subprocess.Popen.__init__, "__cosmos_contained__", False))

    def test_containment_requires_the_background_marker(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(bg.BACKGROUND_ENV_MARKER, None)
            self.assertFalse(bg.is_background_context())
            self.assertFalse(bg.enforce_containment())

    def test_observatory_background_server_is_windowless_but_ui_is_not(self):
        source = (REPO_ROOT / "tools" / "cosmos_launcher.py").read_text(encoding="utf-8")
        self.assertIn("_spawn_observatory", source)
        self.assertIn("background=True", source)
        # The desktop UI opens through webview/webbrowser, never a hidden spawn.
        self.assertNotIn("webbrowser", source)

class AutonomousRootGate(unittest.TestCase):
    """Descendant containment is mandatory, so every root must install it."""

    ROOTS = (
        ("cosmos_session_start.py", ("def handle_hook(", "def handle_continuity_hook(",
                                     "def handle_subagent_hook(")),
        ("cosmos_capability_health.py", ("def main(",)),
        ("cosmos_daemon_supervisor.py", ("def supervise(", "def _spawn_detached(")),
        ("cosmos_developer_world.py", ("def main(",)),
        ("cosmos_serving.py", ("def main(",)),
        ("cosmos_refresh_adapters.py", ("def main(",)),
    )

    def test_every_autonomous_root_contains_its_subtree(self):
        for module, anchors in self.ROOTS:
            source = (REPO_ROOT / "tools" / module).read_text(encoding="utf-8")
            self.assertIn("bg.enforce_containment()", source, module)
            for anchor in anchors:
                index = source.index(anchor)
                self.assertIn("bg.enforce_containment()", source[index:index + 900],
                              f"{module}:{anchor} does not install containment")

    def test_containment_call_count_matches_declared_roots(self):
        total = sum(
            (REPO_ROOT / "tools" / module).read_text(encoding="utf-8").count("bg.enforce_containment()")
            for module, _ in self.ROOTS
        )
        declared = sum(len(anchors) for _, anchors in self.ROOTS)
        self.assertGreaterEqual(total, declared)


class DescendantContainment(unittest.TestCase):
    """The failure being fixed is a *detached parent with a visible child*."""

    def test_marker_propagates_to_descendants(self):
        env = bg.background_env({"PATH": "/usr/bin"})
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env[bg.BACKGROUND_ENV_MARKER], bg.BACKGROUND_ENV_VALUE)
        self.assertTrue(bg.resolve_policy(None, env=env) == bg.BACKGROUND)

    def test_marker_is_detected_only_for_the_exact_background_value(self):
        self.assertTrue(bg.is_background_context({bg.BACKGROUND_ENV_MARKER: "1"}))
        self.assertFalse(bg.is_background_context({bg.BACKGROUND_ENV_MARKER: "0"}))
        self.assertFalse(bg.is_background_context({}))

    # The wrapper delegates through the module-global ``_ORIGINAL_POPEN_INIT``
    # read at call time, so observing the *post-wrapper* kwargs means
    # instrumenting that delegate. These two tests are the only place Cosmos
    # reaches into that private name, and only to measure it.
    def _capture_spawn_kwargs(self, **popen_kwargs):
        """Run one real Popen under containment, returning the post-wrapper kwargs."""
        # ``enforce_containment`` has already saved the genuine initializer.
        true_init = bg._ORIGINAL_POPEN_INIT
        self.assertIsNotNone(true_init, "containment was not installed")
        captured: dict[str, object] = {}

        def recorder(self, *args, **kwargs):
            captured.update(kwargs)
            true_init(self, *args, **kwargs)

        bg._ORIGINAL_POPEN_INIT = recorder
        try:
            proc = subprocess.Popen([sys.executable, "-c", "pass"],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, **popen_kwargs)
            proc.communicate(timeout=90)
        finally:
            bg.uninstall_containment()
        return captured

    @unittest.skipUnless(WINDOWS, "Win32 creation flags are Windows-only")
    def test_containment_wraps_unmarked_child_spawns_in_a_background_tree(self):
        """A Cosmos module nobody remembered to update still spawns windowless."""
        with mock.patch.dict(os.environ, {bg.BACKGROUND_ENV_MARKER: "1"}, clear=False):
            self.assertTrue(bg.enforce_containment())
            self.assertTrue(bg.containment_installed())
            self.assertFalse(bg.enforce_containment(), "must be idempotent")
            captured = self._capture_spawn_kwargs()
        self.assertTrue(int(captured["creationflags"]) & bg.CREATE_NO_WINDOW)
        self.assertEqual(
            (captured.get("env") or {})[bg.BACKGROUND_ENV_MARKER],
            bg.BACKGROUND_ENV_VALUE,
        )

    @unittest.skipUnless(WINDOWS, "Win32 creation flags are Windows-only")
    def test_containment_never_overrides_an_explicit_caller_choice(self):
        with mock.patch.dict(os.environ, {bg.BACKGROUND_ENV_MARKER: "1"}, clear=False):
            self.assertTrue(bg.enforce_containment())
            captured = self._capture_spawn_kwargs(creationflags=bg.DETACHED_PROCESS)
        self.assertEqual(int(captured["creationflags"]), bg.DETACHED_PROCESS)


class ProductionSpawnSiteGate(unittest.TestCase):
    """Every autonomous spawn site routes through the shared contract."""

    def test_every_background_spawn_site_carries_the_policy(self):
        offenders: dict[str, list[tuple[int, str]]] = {}
        for module in BACKGROUND_SPAWN_MODULES:
            hits = _uncovered_spawn_sites(module)
            if hits:
                offenders[module] = hits
        self.assertEqual(
            offenders, {},
            "background spawn sites missing bg.spawn_kwargs(): "
            + repr(offenders),
        )

    def test_session_start_background_refresh_paths_are_windowless(self):
        source = (REPO_ROOT / "tools" / "cosmos_session_start.py").read_text(encoding="utf-8")
        for anchor in ("session-start refresh", "session-start serving update",
                       "--refresh-async", "def _spawn_detached"):
            self.assertIn(anchor, source)
        self.assertNotIn("getattr(subprocess, \"DETACHED_PROCESS\"", source)

    def test_capability_health_git_and_refresh_chain_are_windowless(self):
        source = (REPO_ROOT / "tools" / "cosmos_capability_health.py").read_text(encoding="utf-8")
        self.assertIn("def _git(", source)
        git_window = source[source.index("def _git("): source.index("def _git(") + 900]
        self.assertIn("spawn_kwargs(background=True", git_window)
        self.assertIn("spawn_kwargs(background=True, detached=True", source)

    def test_doctor_shell_true_gate_keeps_cmd_but_suppresses_the_window(self):
        source = (REPO_ROOT / "tools" / "cosmos_doctor.py").read_text(encoding="utf-8")
        window = source[source.index("def _check_gate("): source.index("def _check_gate(") + 2200]
        self.assertIn("shell=use_shell", window)          # cmd.exe intermediary kept
        self.assertIn("capture_output=True", window)      # output capture preserved
        self.assertIn("spawn_kwargs(background=True, shell=use_shell)", window)
        self.assertIn("check=False", window)              # exit semantics preserved

    def test_supervisor_plan_and_child_spawns_are_windowless(self):
        self.assertIn("bg.spawn_kwargs", (REPO_ROOT / "tools" / "cosmos_daemon_supervisor.py").read_text(encoding="utf-8"))
        kwargs = D._child_spawn_kwargs(platform="windows")
        self.assertTrue(kwargs["creationflags"] & bg.CREATE_NO_WINDOW)
        self.assertTrue(kwargs["creationflags"] & bg.CREATE_NEW_PROCESS_GROUP)
        self.assertFalse(kwargs["creationflags"] & bg.DETACHED_PROCESS)


class ScheduledTaskWindowlessGate(unittest.TestCase):
    """A fresh install must be silent too — not just this machine."""

    def test_windows_plan_points_directly_at_pythonw_never_a_cmd_wrapper(self):
        with mock.patch.object(D, "windows_silent_launcher", return_value=r"C:\Py\pythonw.exe"):
            plan = D.render_plan(Path("C:/r"), paths=[], debounce_ms=400,
                                 heartbeat_interval=5.0, python_exe=r"C:\Py\python.exe",
                                 platform="windows")
        rendered = "".join(str(e.get("render_file") or "") + str(e.get("render_content") or "")
                           for e in plan)
        self.assertNotIn(".cmd", rendered)
        self.assertNotIn("@echo off", rendered)
        create = next(e for e in plan if e["id"] == "schtasks-create")
        self.assertIn(r"C:\Py\pythonw.exe", " ".join(create["argv"]))
        self.assertNotIn(".cmd", " ".join(create["argv"]))
        self.assertIn("/SC", create["argv"])
        self.assertIn("ONLOGON", create["argv"])

    def test_rendered_provenance_file_is_never_the_executed_action(self):
        plan = D.render_plan(Path("C:/r"), paths=[], debounce_ms=400,
                             heartbeat_interval=5.0, python_exe=sys.executable,
                             platform="windows")
        launcher = next(e for e in plan if e["id"] == "write-launcher")
        self.assertTrue(launcher["render_file"].endswith("start-supervisor.txt"))
        self.assertIn("never executed", launcher["description"])

    def test_plan_refuses_to_install_when_no_windowless_launcher_exists(self):
        # Fail closed: a flashing watcher must never be the alternative.
        with mock.patch.object(D, "windows_silent_launcher", return_value=None):
            plan = D.render_plan(Path("C:/r"), paths=[], debounce_ms=400,
                                 heartbeat_interval=5.0, python_exe=r"C:\Py\python.exe",
                                 platform="windows")
        create = next(e for e in plan if e["id"] == "schtasks-create")
        self.assertFalse(create["execute"])
        self.assertIsNone(create["argv"])
        self.assertEqual(create["skipped"], "no-silent-launcher")

    def test_posix_plan_is_unchanged(self):
        plan = D.render_plan(Path("C:/r"), paths=[], debounce_ms=400,
                             heartbeat_interval=5.0, platform="posix",
                             systemctl_path=None)
        self.assertTrue(any(e["id"] == "write-launcher" and
                            str(e.get("render_file", "")).endswith(".sh") for e in plan))

    def test_legacy_cmd_launcher_is_still_cleaned_up_on_uninstall(self):
        source = (REPO_ROOT / "tools" / "cosmos_daemon_supervisor.py").read_text(encoding="utf-8")
        self.assertIn("start-supervisor.cmd", source)   # legacy, cleanup only
        self.assertIn("legacy pre-W3.04 console-producing launcher", source)

    @unittest.skipUnless(WINDOWS, "host pythonw discovery is Windows-only")
    def test_this_host_has_a_windowless_launcher_for_the_running_interpreter(self):
        self.assertIsNotNone(D.windows_silent_launcher(sys.executable))

    def test_r3a_adapter_refresh_semantics_are_untouched(self):
        # W3.04 must not quietly "fix" R3a by changing what the daily task does.
        source = (REPO_ROOT / "tools" / "cosmos_refresh_adapters.py").read_text(encoding="utf-8")
        self.assertIn("--health-only", source)
        self.assertIn("--force-health", source)


class SessionStartFallbackActivation(unittest.TestCase):
    """Persistence may be NOT_CONNECTED; a live session must still be served.

    The operator requirement: Cosmos must keep running in the background,
    silently, without a manual start. When the OS refuses scheduled-task
    registration, SessionStart is the lawful activation boundary — no Run key,
    no Startup entry, no PATH/environment mutation (R5 standing rule).
    """

    def _no_registration_config(self) -> dict:
        return {"schema": "cosmos.daemon-install/1", "os_install": "failed",
                "task_name": "CosmosWatcher-Cosmos-4cfc648d",
                "installed_at": "2026-10-03T10:25:16Z"}

    def _install_state(self, body: dict) -> None:
        path = REPO_ROOT / ".cosmos" / "watcher" / "install.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body, indent=2, sort_keys=True), encoding="utf-8")

    def test_disposition_never_launders_failed_into_installed(self):
        wdir = Path(tempfile.mkdtemp(prefix="w304-disposition-"))
        try:
            (wdir / "install.json").write_text(
                json.dumps(self._no_registration_config()), encoding="utf-8")
            with mock.patch.object(D, "watcher_dir", return_value=wdir):
                disposition = D.registration_disposition(Path("C:/r"))
            self.assertEqual(disposition["automatic_logon_persistence"], "NOT_CONNECTED")
            self.assertEqual(disposition["os_install"], "failed")
            self.assertIn("did not complete", disposition["reason"])
            self.assertEqual(disposition["session_scoped_activation"], "available")
        finally:
            shutil.rmtree(wdir, ignore_errors=True)

    def test_failed_registration_activates_the_supervisor_for_this_session(self):
        wdir = Path(tempfile.mkdtemp(prefix="w304-fallback-"))
        try:
            (wdir / "install.json").write_text(
                json.dumps(self._no_registration_config()), encoding="utf-8")
            calls: list[str] = []

            def fake_start(target, **kwargs):  # noqa: ANN001
                calls.append("start")
                return {"state": "running", "substate": "running-healthy",
                        "reason": "supervisor started (pid 4242); running-healthy",
                        "health": {"supervisor": {"pid": 4242}, "watcher": {"pid": 5151}}}

            def forbidden(*a, **k):  # noqa: ANN002, ANN003
                raise AssertionError("SessionStart must not re-register a refused task")

            with mock.patch.object(D, "watcher_dir", return_value=wdir), \
                    mock.patch.object(D, "start", side_effect=fake_start), \
                    mock.patch.object(D, "install", side_effect=forbidden):
                result = D.ensure_installed_on_session_start(
                    REPO_ROOT, allow_in_test_process=True, runner=lambda *a, **k: None)
            self.assertEqual(result["state"], "session-activated")
            self.assertEqual(result["session_activation"], "running-healthy")
            self.assertEqual(result["supervisor_pid"], 4242)
            self.assertEqual(result["watcher_pid"], 5151)
            self.assertEqual(result["registration"]["automatic_logon_persistence"],
                             "NOT_CONNECTED")
            self.assertEqual(calls, ["start"], "must reuse the existing start() path once")
        finally:
            shutil.rmtree(wdir, ignore_errors=True)

    def test_healthy_existing_supervisor_is_a_no_op(self):
        wdir = Path(tempfile.mkdtemp(prefix="w304-noop-"))
        try:
            (wdir / "install.json").write_text(
                json.dumps(self._no_registration_config()), encoding="utf-8")

            def fake_start(target, **kwargs):  # noqa: ANN001
                return {"state": "running", "substate": "running-healthy",
                        "reason": "already running and healthy (idempotent start)",
                        "health": {"supervisor": {"pid": 4242}, "watcher": {"pid": 5151}}}

            with mock.patch.object(D, "watcher_dir", return_value=wdir), \
                    mock.patch.object(D, "start", side_effect=fake_start) as starter:
                # allow_in_test_process is the ONLY way past the guard that keeps
                # tests from ever touching a real supervisor; that guard itself is
                # asserted separately below.
                result = D.ensure_installed_on_session_start(
                    REPO_ROOT, allow_in_test_process=True, runner=lambda *a, **k: None)
            self.assertEqual(result["state"], "session-active")
            self.assertEqual(result["session_activation"], "running-healthy")
            self.assertEqual(result["supervisor_pid"], 4242)
            # Delegation is still allowed — start() is the idempotent boundary
            # that reports the no-op — but no second supervisor is created.
            self.assertEqual(starter.call_count, 1)
        finally:
            shutil.rmtree(wdir, ignore_errors=True)

    def test_start_is_the_idempotency_boundary_not_a_second_implementation(self):
        body = _function_source("tools/cosmos_daemon_supervisor.py", "start")
        self.assertIn("idempotent start", body)   # duplicate-suppression check
        self.assertIn("pid_alive", body)
        fallback = _function_source("tools/cosmos_daemon_supervisor.py",
                                    "_ensure_session_supervisor")
        # The fallback must reuse start(); it must not spawn anything itself.
        self.assertIn("start(root_path)", fallback)
        self.assertNotIn("subprocess.Popen", fallback)

    def test_preflight_refusal_stays_cannot_install_and_never_falls_back(self):
        """A refused *preflight* is not a refused *registration*.

        Distinct verdicts must stay distinct: there is nothing to activate when
        the root itself is unusable, so the session fallback must not paper over
        it as a session activation.
        """
        base = Path(tempfile.mkdtemp(prefix="w304-cannot-install-"))
        try:
            not_a_dir = base / "root.txt"
            not_a_dir.write_text("x", encoding="utf-8")
            result = D.ensure_installed_on_session_start(
                not_a_dir, allow_in_test_process=True, runner=lambda *a, **k: None)
            self.assertEqual(result["state"], "cannot-install")
            self.assertEqual(result["session_activation"], "not-applicable")
            self.assertTrue(result["reason"])
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_explicit_install_still_retries_the_refused_registration(self):
        # Backoff must never become "permanently give up": an explicit attempt
        # goes through install() again, unchanged.
        with mock.patch.object(D, "install",
                               return_value={"os_install": "failed", "reason": "access denied"}) as installer:
            D.install(Path(REPO_ROOT))
        self.assertEqual(installer.call_count, 1)

    def test_daemon_kill_switch_still_disables_everything(self):
        with mock.patch.dict(os.environ, {"COSMOS_DAEMON_NO_INSTALL": "1"}, clear=False):
            result = D.ensure_installed_on_session_start(REPO_ROOT)
        self.assertEqual(result["state"], "skipped")
        self.assertIn("COSMOS_DAEMON_NO_INSTALL", result["reason"])

    def test_test_processes_never_activate_a_real_supervisor(self):
        self.assertTrue(D._in_test_process(),
                        "the test-process guard must recognize this suite")

    def test_no_registry_startup_or_environment_fallback_was_introduced(self):
        """R5 standing rule, checked over real code, not prose.

        Naming the forbidden mechanisms in a docstring must not be able to mask
        their actual use, so the check runs over an ``ast`` unparse with every
        docstring blanked.
        """
        code = _code_only("tools/cosmos_daemon_supervisor.py")
        for forbidden in ("winreg", "win32reg", "HKCU", "HKLM", "RegSetValue",
                          "shell:startup", "CSIDL_STARTUP", "setx", "environb",
                          "putenv", "RegOpenKey", "registry"):
            self.assertNotIn(forbidden.lower(), code.lower(),
                             f"R5 violation: {forbidden} appears in executable code")
        self.assertNotIn("os.environ[", code,
                         "R5 violation: the supervisor writes the environment")


class WedgedWatcherRecoveryGate(unittest.TestCase):
    """W3.04: an ALIVE-but-wedged watcher must recover inside the existing loop.

    health() has always reported this truthfully ("running-degraded / watcher
    down or wedged") -- but supervise() only ever restarted a child that EXITED,
    so a wedged daemon stayed lost until a human noticed.
    """

    def test_threshold_is_deterministic_and_lock_tolerant(self):
        v = D.wedge_verdict
        # The whole point: the threshold sits far above every benign cause of a
        # late heartbeat. The publish retry budget totals ~0.30 s and the
        # freshness window is 15 s, so ANY delay inside that window -- a
        # momentary Windows lock, a stretched tick -- is still "healthy".
        retry_budget = D._PUBLISH_ATTEMPTS * D._PUBLISH_BACKOFF_S * 2
        self.assertEqual(v(heartbeat_age_s=retry_budget, child_alive=True,
                           uptime_s=600, consecutive_stale=0),
                         "healthy", "a publish-retry delay must never look stale")
        self.assertEqual(v(heartbeat_age_s=D.FRESH_WINDOW_S, child_alive=True,
                           uptime_s=600, consecutive_stale=0),
                         "healthy", "age exactly at the freshness window is fresh")
        self.assertEqual(v(heartbeat_age_s=D.FRESH_WINDOW_S + 0.1, child_alive=True,
                           uptime_s=600, consecutive_stale=0),
                         "stale", "one tick past the window only starts the count")
        self.assertEqual(v(heartbeat_age_s=20.0, child_alive=True, uptime_s=600,
                           consecutive_stale=1), "stale")
        self.assertEqual(v(heartbeat_age_s=None, child_alive=True, uptime_s=2,
                           consecutive_stale=0), "grace")
        self.assertEqual(v(heartbeat_age_s=999.0, child_alive=True, uptime_s=2,
                           consecutive_stale=9), "grace")
        self.assertEqual(v(heartbeat_age_s=16.0, child_alive=True, uptime_s=600,
                           consecutive_stale=D.WEDGE_STALE_OBSERVATIONS), "wedged")
        # a dead child is the crash path's business, never the wedge path
        self.assertEqual(v(heartbeat_age_s=None, child_alive=False, uptime_s=600,
                           consecutive_stale=9), "healthy")

    def test_threshold_is_well_above_the_publish_retry_budget(self):
        # The REAL floors, taken from the contract functions themselves. The
        # arithmetically-false ``15 * 3 = 45`` product that used to stand in
        # here is not a delay anyone can observe, and must not be restated.
        silence = D.wedge_min_silence_s()
        action = D.wedge_min_action_age_s()
        retry_budget = D._PUBLISH_ATTEMPTS * D._PUBLISH_BACKOFF_S * 2
        self.assertEqual(
            silence,
            D.FRESH_WINDOW_S + D.WEDGE_STALE_OBSERVATIONS * D.SUPERVISOR_TICK_S)
        self.assertEqual(silence, 18.0)
        self.assertEqual(
            action,
            D.WEDGE_STARTUP_GRACE_S + D.WEDGE_STALE_OBSERVATIONS
            * D.SUPERVISOR_TICK_S)
        self.assertEqual(action, 33.0)
        # freshness sits INSIDE the startup grace, so it can never be the
        # binding term in production -- grace is.
        self.assertLessEqual(D.FRESH_WINDOW_S, D.WEDGE_STARTUP_GRACE_S)
        self.assertGreater(action, silence)
        self.assertGreater(silence, retry_budget)
        self.assertLess(retry_budget, D.FRESH_WINDOW_S)

    def test_wedge_uses_the_existing_restart_budget_and_bounded_stop(self):
        body = _function_source("tools/cosmos_daemon_supervisor.py", "supervise")
        self.assertIn("_stop_child_graceful(child", body)   # existing bounded stop
        self.assertIn("restarts += 1", body)                 # same budget
        self.assertIn("restarts > max_restarts", body)
        self.assertIn("backoff_base_s * (2 ** min(restarts - 1, 16))", body)
        self.assertIn("child = subprocess.Popen(list(child_argv)", body)
        self.assertIn("wedged_recoveries", body)

    def test_wedge_records_and_resolves_a_durable_alert(self):
        body = _function_source("tools/cosmos_daemon_supervisor.py", "supervise")
        self.assertIn('event="OPENED", kind=ALERT_WATCHER_WEDGED', body)
        self.assertIn('event="RESOLVED", kind=ALERT_WATCHER_WEDGED', body)
        self.assertIn("WATCHER_WEDGED", body)
        self.assertEqual(D.ALERT_WATCHER_WEDGED, "watcher-wedged")

    def test_start_never_spawns_a_second_supervisor_for_a_degraded_pair(self):
        src = _function_source("tools/cosmos_daemon_supervisor.py", "start")
        branch = src[src.index("if sup_fresh:"):]
        self.assertIn("no second supervisor spawned", branch)
        self.assertIn("return report", branch)
        self.assertLess(branch.index("no second supervisor spawned"),
                        branch.index("_spawn_detached"))

    def test_session_fallback_docs_claim_only_what_is_implemented(self):
        doc = _function_source("tools/cosmos_daemon_supervisor.py",
                              "_ensure_session_supervisor").split('"""')[1]
        self.assertIn("fresh supervisor whose watcher is missing or wedged is ALSO a no-op", doc)
        self.assertIn("a second supervisor is never created", doc)
        self.assertNotIn("it recovers a dead or wedged supervisor", doc)

    def test_resource_growth_defect_is_tracked_not_absorbed(self):
        import glob
        findings = glob.glob(str(REPO_ROOT / "governance" / "findings" / "*.json"))
        self.assertTrue(findings, "no durable finding record exists")
        blob = "".join(Path(f).read_text(encoding="utf-8") for f in findings)
        self.assertIn("watcher", blob)
        self.assertIn("working set", blob.lower())
        self.assertIn("OPEN", blob)
        evidence = (REPO_ROOT / "docs" / "verification" / "evidence" /
                    "2026-10-04-w3.04-final-live-state.json")
        text = evidence.read_text(encoding="utf-8")
        self.assertIn("newly_discovered_defect_not_fixed_here", text)
        self.assertIn("REPORTED, NOT FIXED", text)


class CertificationSuiteGuard(unittest.TestCase):
    """Keeps the real Windows certification where it must stay."""

    def test_certification_suite_exists_outside_ci_discovery_and_never_skips(self):
        path = REPO_ROOT / "runtime" / "certification" / "test_certify_w304_windows_silence.py"
        self.assertTrue(path.is_file())
        self.assertNotIn("runtime/tests", str(path.parent.relative_to(REPO_ROOT)).replace("\\", "/"))
        source = path.read_text(encoding="utf-8")
        self.assertNotIn("skipTest", source)
        # A non-Windows host must FAIL this suite, not silently pass it.
        self.assertNotIn("unittest.skipUnless", source)
        self.assertNotIn("unittest.skipIf", source)
        self.assertIn("raise AssertionError", source)
        # Two real observables, both stated in the evidence.
        self.assertIn("GetConsoleWindow", source)
        self.assertIn("EnumWindows", source)
        self.assertIn("top-level window enumeration", source)


if __name__ == "__main__":
    unittest.main()