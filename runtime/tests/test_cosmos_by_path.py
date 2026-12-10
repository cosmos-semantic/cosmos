"""X-064: the tools the CI workflow and the git hooks start by their path must run.

``.github/workflows/cosmos-enforce.yml`` and the git hooks start these modules by their path
(``python tools/cosmos.py health --gate``, ``python tools/cosmos_capture_hook.py --repo ...``). Python then puts the
tools folder, not the repository root, on ``sys.path``, so an import of ``from tools import ...`` fails and the tool
dies before it does anything: the workflow is red, the hook never runs a check, and the capability register reports
the capabilities that use them as errors.

The regression test starts each of them by its path and asserts it reaches its usage.
"""
from __future__ import annotations

import json
import os
import shutil
import site
import sys
import tempfile
import unittest
import venv
import zipfile
from pathlib import Path

from tools import cosmos_proc as subprocess

REPO = Path(__file__).resolve().parents[2]

# the modules the CI workflow, the git hooks and the serving plane start by their path
ENTRY_POINTS = (
    "cosmos.py",
    "cosmos_capability_health.py",
    "cosmos_capture_hook.py",
    "cosmos_obligations.py",
    "cosmos_session_start.py",
    "cosmos_session_lifecycle.py",
    "cosmos_guard.py",
    "cosmos_mcp_server.py",
    "cosmos_packet.py",
)


class StartsByPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-entrypoints-")
        self.addCleanup(temporary.cleanup)
        self.foreign = Path(temporary.name)
        home = self.foreign / "home"
        home.mkdir()
        if os.name == "nt" and (appdata := os.environ.get("APPDATA")):
            py_user = Path(appdata) / "Python"
            if py_user.is_dir():
                try:
                    import _winapi
                    dest = home / "Python"
                    _winapi.CreateJunction(str(py_user), str(dest))
                    self.addCleanup(lambda: os.rmdir(str(dest)))
                except Exception:
                    pass
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("COSMOS_", "CLAUDE_", "PYTHON"))}
        self.env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home), LOCALAPPDATA=str(home),
                        PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")

    def assert_usage(self, done, name):
        self.assertNotIn("ModuleNotFoundError", done.stderr)
        self.assertNotIn("ImportError", done.stderr, done.stderr)
        expected_code = {
            "cosmos_session_start.py": 2,
            "cosmos_session_lifecycle.py": 2,
            "cosmos_guard.py": 64,
        }.get(name, 0)
        self.assertEqual(done.returncode, expected_code, done.stdout + done.stderr)
        text = (done.stdout + done.stderr).lower()
        self.assertTrue(
            "usage" in text or "cosmos" in text or "sessionstart" in text or "guard" in text or "mcp" in text,
            f"Expected usage/doc for {name}, got: {text[:200]}"
        )

    def test_every_entry_point_runs_when_it_is_started_by_its_path(self):
        for name in ENTRY_POINTS:
            with self.subTest(tool=name):
                script = REPO / "tools" / name
                self.assertTrue(script.is_file(), script)
                # SessionStart, lifecycle and guard need only stdlib imports before dispatch, so they
                # also exclude site packages: an editable install must not mask
                # their missing bootstrap. The CLI still needs its jsonschema dependency.
                isolation = ["-I", "-S"] if name in ("cosmos_session_start.py", "cosmos_session_lifecycle.py", "cosmos_guard.py") else ["-E"]
                done = subprocess.run([sys.executable, *isolation, "-X", "utf8", "-B", str(script), "--help"],
                                      capture_output=True, text=True, encoding="utf-8",
                                      timeout=60, cwd=str(self.foreign), env=self.env)
                self.assert_usage(done, name)

    def test_the_serving_plane_runs_when_it_is_started_by_its_path(self):
        # X-130: every session start launches the serving update by its path. Its import of the Cosmos package ran before
        # the path bootstrap, so from another folder the update died at import and merged main never reached the live hooks.
        script = REPO / "tools" / "cosmos_serving.py"
        self.assertTrue(script.is_file(), script)
        done = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", str(script), "status"],
                              capture_output=True, text=True, encoding="utf-8", timeout=60,
                              cwd=str(self.foreign), env=self.env)
        self.assertNotIn("ModuleNotFoundError", done.stderr, done.stderr)
        self.assertNotIn("ImportError", done.stderr, done.stderr)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('"installed"', done.stdout)

    def test_the_same_tools_run_as_modules(self):
        """The form the product uses: imported as a module, not started by a path."""
        for name in ENTRY_POINTS:
            with self.subTest(tool=name):
                module = "tools." + name[:-3]
                done = subprocess.run([sys.executable, "-B", "-m", module, "--help"],
                                      capture_output=True, text=True, encoding="utf-8",
                                      timeout=60, cwd=str(REPO), env=self.env)
                self.assert_usage(done, name)

    def test_own_package_wins_over_an_unrelated_regular_tools_package(self):
        collision = self.foreign / "tools"
        collision.mkdir()
        (collision / "__init__.py").write_text("raise RuntimeError('foreign tools package executed')\n", encoding="utf-8")
        # Prepending Cosmos is not enough when tools is a namespace package:
        # Python would otherwise prefer a regular package later on sys.path.
        code = ("import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]; "
                "import tools.cosmos_session_start as entry; "
                "from pathlib import Path; "
                "assert Path(entry.__file__).resolve() == Path(sys.argv[1], 'tools/cosmos_session_start.py').resolve()")
        done = subprocess.run([sys.executable, "-I", "-S", "-X", "utf8", "-B", "-c", code, str(REPO), str(self.foreign)],
                              capture_output=True, text=True, encoding="utf-8", timeout=60,
                              cwd=str(self.foreign), env=self.env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_own_wheel_installs_and_runs_as_an_independent_package(self):
        # A standalone wheel build and install proves the package markers,
        # distribution metadata and console scripts resolve against the
        # installed distribution rather than the surrounding repository.
        with tempfile.TemporaryDirectory(prefix="cosmos-wheel-") as sandbox:
            base = Path(sandbox)
            source = base / "source"
            shutil.copytree(REPO, source,
                            ignore=shutil.ignore_patterns(".git", ".claude", ".venv*", "build", "dist",
                                                          "*.egg-info", "__pycache__", ".cosmos"))
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith(("COSMOS_", "CLAUDE_", "PYTHON"))}
            env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")

            def run(argv: list[str], cwd: Path) -> str:
                done = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True,
                                      encoding="utf-8", timeout=120)
                self.assertEqual(done.returncode, 0, done.stdout[-3000:] + done.stderr[-3000:])
                return done.stdout

            wheels = base / "wheels"
            wheels.mkdir()
            run([sys.executable, "-B", "-c",
                 "from setuptools.build_meta import build_wheel; import sys; build_wheel(sys.argv[1])",
                 str(wheels)], source)
            wheel = next(wheels.glob("*.whl"))
            with zipfile.ZipFile(wheel) as archive:
                names = set(archive.namelist())
                metadata_name = next(name for name in names if name.endswith(".dist-info/METADATA"))
                metadata = archive.read(metadata_name).decode("utf-8")
            versions = [line.partition(": ")[2] for line in metadata.splitlines()
                        if line.lower().startswith("version:")]
            self.assertEqual(versions, ["1.6.0.dev8"],
                             "the wheel metadata must identify the 1.6.0.dev8 release")
            # Keep the pre-existing tools subpackages and runtime; adding the
            # package marker must not silently change wheel discovery.
            for relative in ("tools/__init__.py", "tools/cosmos.py", "tools/cosmos_session_start.py",
                             "tools/adapter_families/core_cli.py", "tools/cosmos_retrieval/__init__.py",
                             "runtime/cosmos_runtime/__init__.py"):
                self.assertIn(relative, names)
            # X-173/X-174: Cosmos is a CLI + MCP product. The wheel must not
            # resurrect the retired Studio/Observatory/Control Center surfaces
            # or keep the pywebview desktop dependency alive.
            retired = ("tools/studio/", "tools/observatory/", "tools/control_center/",
                       "tools/cosmos_studio_app.py", "tools/cosmos_observe.py",
                       "tools/cosmos_control_center.py", "tools/cosmos_launcher.py",
                       "tools/cosmos_observation_projection.py", "tools/cosmos_visibility_policy.py",
                       "tools/harness_staging_sync.py")
            self.assertEqual(sorted(name for name in names if name.startswith(retired)), [],
                             "the wheel still ships retired UI modules or assets")
            self.assertEqual(sorted(name for name in names if name.endswith((".html", ".css", ".png", ".svg"))),
                             [], "the wheel still ships browser UI assets")
            requires = [line for line in metadata.splitlines() if line.lower().startswith("requires-dist:")]
            self.assertEqual([line for line in requires if "pywebview" in line.lower()], [],
                             "the wheel still declares the retired pywebview desktop extra")

            environment = base / "environment"
            venv.EnvBuilder(with_pip=False, system_site_packages=True).create(environment)
            site_packages = environment / ("Lib" if os.name == "nt" else f"lib/python{sys.version_info.major}.{sys.version_info.minor}") / "site-packages"
            user_site = site.getusersitepackages()
            if os.path.isdir(user_site):
                (site_packages / "user_site.pth").write_text(user_site + "\n", encoding="utf-8")
            python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            # An inherited same-version editable distribution is not this wheel.
            # Install into the explicitly targeted disposable environment regardless.
            run([sys.executable, "-B", "-m", "pip", "--python", str(python), "install",
                 "--ignore-installed", "--no-deps", "--no-index", str(wheel)], base)
            foreign = base / "unrelated-project"
            foreign.mkdir()
            collision = foreign / "tools"
            collision.mkdir()
            (collision / "__init__.py").write_text("raise RuntimeError('foreign tools package executed')\n",
                                                 encoding="utf-8")
            output = run([str(python), "-I", "-X", "utf8", "-B", "-c",
                          "import json,tools,tools.cosmos_session_start as s,jsonschema; "
                          "print(json.dumps([tools.__file__,s.__file__]))"], foreign)
            package, entry = map(Path, json.loads(output))
            self.assertTrue(package.resolve().is_relative_to(environment.resolve()), package)
            self.assertTrue(entry.resolve().is_relative_to(environment.resolve()), entry)
            self.assertIn("usage", run([str(python), "-I", "-X", "utf8", "-B", "-m", "tools.cosmos", "--help"],
                                       foreign).lower())
            # Use the wheel's actual script, not a source copy or runpy substitute.
            done = subprocess.run([str(python), "-I", "-X", "utf8", "-B", str(entry), "--help"],
                                  cwd=str(foreign), env=env, capture_output=True, text=True,
                                  encoding="utf-8", timeout=60)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            self.assertIn("Cosmos SessionStart binding", done.stdout)
            console = environment / ("Scripts/cosmos.exe" if os.name == "nt" else "bin/cosmos")
            self.assertIn("usage", run([str(console), "--help"], foreign).lower())

            (foreign / "README.md").write_text("# A separate installed Cosmos project\n", encoding="utf-8")
            run(["git", "init", "-q"], foreign)
            run(["git", "add", "README.md"], foreign)
            run(["git", "-c", "user.name=entrypoint-test", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "seed"], foreign)
            head = run(["git", "rev-parse", "HEAD"], foreign).strip()
            run([str(python), "-I", "-X", "utf8", "-B", "-c",
                 "from pathlib import Path; from tools.cosmos15_operator import bootstrap_developer_project; "
                 "bootstrap_developer_project(Path.cwd())"], foreign)
            manifest = json.loads((foreign / "cosmos.environment.json").read_text(encoding="utf-8"))
            # This is a real installed binding command: source checkout absent,
            # foreign cwd and same-name foreign tools package still in place.
            projection = json.loads(run([str(python), "-I", "-X", "utf8", "-B", "-m",
                                         "tools.cosmos_session_start", "bind", "--root", str(foreign),
                                         "--adapter", "codex"], foreign))
            self.assertEqual(projection["adapter_id"], "codex")
            self.assertEqual(projection["envelope"]["world_id"], manifest["environment_id"])
            self.assertEqual(projection["envelope"]["head_sha"], head)
            self.assertEqual(Path(projection["envelope"]["workspace"]["root"]).resolve(), foreign.resolve())


class PacketContractTests(unittest.TestCase):
    """F-033: dependency-aware task briefs, TaskContract locks, and Honest-Broker verification."""

    def _init_temp_repo(self) -> tuple[Path, str]:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-packet-")
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

        def git(*args: str) -> str:
            done = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
            )
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return done.stdout.strip()

        git("init", "-q")
        git("config", "user.name", "packet-test")
        git("config", "user.email", "packet@example.invalid")

        (repo / "pkg").mkdir()
        (repo / "tests").mkdir()
        (repo / "docs").mkdir()
        (repo / "AGENTS.md").write_text("# Test repo rules\n", encoding="utf-8")
        (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (repo / "pkg" / "core_mod.py").write_text("VALUE = 1\n", encoding="utf-8")
        (repo / "pkg" / "adjacent_mod.py").write_text("from pkg.core_mod import VALUE\n", encoding="utf-8")
        (repo / "pkg" / "alias_caller.py").write_text("from pkg import core_mod\n", encoding="utf-8")
        (repo / "pkg" / "lookalike_mod.py").write_text("OTHER = 2\n", encoding="utf-8")
        (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (repo / "tests" / "test_core_mod.py").write_text(
            "import unittest\nfrom pkg.core_mod import VALUE\n\n"
            "class CoreTest(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertEqual(VALUE, 1)\n",
            encoding="utf-8",
        )
        (repo / "docs" / "backlog.json").write_text(
            json.dumps({
                "items": [{
                    "id": "F-900",
                    "kind": "feature",
                    "status": "open",
                    "title": "Update core_mod calculation",
                    "now_possible": "core_mod computes the updated value cleanly.",
                    "proof": "python -m unittest tests.test_core_mod",
                }]
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        (repo / "cosmos-memory.jsonl").write_text(
            json.dumps({
                "id": "mem:deadbeef12345678",
                "op": "add",
                "kind": "lesson",
                "statement": "core_mod changes must preserve downstream compatibility \u2014 adjacent_mod",
                "about": ["pkg/core_mod.py", "F-900"],
                "supersedes": None,
                "created_at": "2026-12-02T00:00:00+00:00",
                "head": None,
                "provenance": {"harness": "test", "session": None},
            }) + "\n",
            encoding="utf-8",
        )
        git("add", ".")
        git("commit", "-qm", "seed repo")
        head = git("rev-parse", "HEAD")
        return repo, head

    def _run_cli(self, argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        return subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=60,
        )

    def test_packet_brief_includes_sha_goal_blast_radius_and_lesson(self):
        from tools.cosmos15_operator import bootstrap_developer_project

        repo, head = self._init_temp_repo()
        bootstrap_developer_project(repo)

        json_done = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "brief",
             "--repo", str(repo), "--id", "F-900", "--files", "pkg/core_mod.py", "--json"],
            REPO,
        )
        self.assertEqual(json_done.returncode, 0, json_done.stdout + json_done.stderr)
        data = json.loads(json_done.stdout)
        self.assertEqual(data["head_sha"], head)
        self.assertEqual(data["backlog_item"]["id"], "F-900")
        self.assertIn("tests/test_core_mod.py", data["affected_tests"])
        self.assertIn("pkg/adjacent_mod.py", data["adjacent_importers"])
        self.assertIn("pkg/alias_caller.py", data["adjacent_importers"])
        self.assertTrue(
            any("core_mod changes must preserve" in m["statement"] for m in data["matched_lessons"]),
            data["matched_lessons"],
        )

        md_done = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "brief",
             "--repo", str(repo), "--id", "F-900", "--files", "pkg/core_mod.py"],
            REPO,
        )
        self.assertEqual(md_done.returncode, 0, md_done.stdout + md_done.stderr)
        for heading in (
            "## 1. Base SHA & Authority",
            "## 2. Goal",
            "## 3. In-Scope Candidate Files, Blast Radius & Matched Lessons",
            "## 4. Adjacent Lookalikes & Out-of-Scope Candidates",
            "## 5. Proof & Affected Tests",
            "## 6. Required Raw Handback Contract",
        ):
            self.assertIn(heading, md_done.stdout)
        self.assertIn(head, md_done.stdout)
        self.assertIn("tests/test_core_mod.py", md_done.stdout)
        self.assertIn("pkg/adjacent_mod.py", md_done.stdout)
        self.assertIn("pkg/alias_caller.py", md_done.stdout)
        self.assertIn("\u2014 adjacent_mod", md_done.stdout)

    def test_scout_contract_passes_when_clean_and_fails_on_any_change(self):
        repo, _head = self._init_temp_repo()
        create = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "contract",
             "--repo", str(repo), "--id", "F-900-scout", "--mode", "scout"],
            REPO,
        )
        self.assertEqual(create.returncode, 0, create.stdout + create.stderr)
        contract_file = repo / ".cosmos" / "contracts" / "F-900-scout.json"
        self.assertTrue(contract_file.is_file())
        contract_data = json.loads(contract_file.read_text(encoding="utf-8"))
        self.assertEqual(contract_data["mode"], "scout")
        self.assertEqual(contract_data["write_allowlist"], [])

        # Contract file itself inside .cosmos/contracts/ must never self-trigger a failure.
        clean = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.assertEqual(json.loads(clean.stdout)["verdict"], "PASS")

        # Any untracked or tracked edit must fail closed in scout mode.
        (repo / "stray.txt").write_text("oops\n", encoding="utf-8")
        dirty_untracked = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertNotEqual(dirty_untracked.returncode, 0)
        res_u = json.loads(dirty_untracked.stdout)
        self.assertEqual(res_u["verdict"], "FAIL")
        self.assertIn("stray.txt", [x["path"] for x in res_u["unauthorized_files"]])
        (repo / "stray.txt").unlink()

        (repo / "pkg" / "core_mod.py").write_text("VALUE = 2\n", encoding="utf-8")
        dirty_mod = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertNotEqual(dirty_mod.returncode, 0)
        res_m = json.loads(dirty_mod.stdout)
        self.assertEqual(res_m["verdict"], "FAIL")
        self.assertIn("pkg/core_mod.py", [x["path"] for x in res_m["unauthorized_files"]])

        # Passing --allow in scout mode is rejected cleanly.
        bad_scout = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "contract",
             "--repo", str(repo), "--id", "bad-scout", "--mode", "scout", "--allow", "pkg/core_mod.py"],
            REPO,
        )
        self.assertEqual(bad_scout.returncode, 2)

    def test_worker_contract_allowlist_out_of_scope_and_verification_cmds(self):
        repo, base_head = self._init_temp_repo()
        ok_cmd = f'"{sys.executable}" -B -m unittest tests.test_core_mod'
        create = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "contract",
             "--repo", str(repo), "--id", "F-900-worker", "--mode", "worker",
             "--base", base_head,
             "--allow", "pkg/core_mod.py,tests/test_core_mod.py",
             "--deny", "pkg/lookalike_mod.py,AGENTS.md",
             "--verify", ok_cmd],
            REPO,
        )
        self.assertEqual(create.returncode, 0, create.stdout + create.stderr)
        contract_file = repo / ".cosmos" / "contracts" / "F-900-worker.json"

        # Allowed edit + passing command -> PASS
        (repo / "pkg" / "core_mod.py").write_text("VALUE = 10\n", encoding="utf-8")
        (repo / "tests" / "test_core_mod.py").write_text(
            "import unittest\nfrom pkg.core_mod import VALUE\n\n"
            "class CoreTest(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertEqual(VALUE, 10)\n",
            encoding="utf-8",
        )
        passed = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        pdata = json.loads(passed.stdout)
        self.assertEqual(pdata["verdict"], "PASS")
        self.assertEqual(pdata["unauthorized_files"], [])
        self.assertEqual(pdata["verification_results"][0]["returncode"], 0)

        # Edit outside allowlist -> FAIL naming offending file
        (repo / "pkg" / "adjacent_mod.py").write_text("from pkg.core_mod import VALUE\nEXTRA = VALUE\n", encoding="utf-8")
        outside = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertNotEqual(outside.returncode, 0)
        odata = json.loads(outside.stdout)
        self.assertEqual(odata["verdict"], "FAIL")
        self.assertIn("pkg/adjacent_mod.py", [x["path"] for x in odata["unauthorized_files"]])
        self.assertIn("pkg/adjacent_mod.py", odata["scope_request"])
        (repo / "pkg" / "adjacent_mod.py").write_text("from pkg.core_mod import VALUE\n", encoding="utf-8")

        # Edit matching out_of_scope -> FAIL naming offending file
        (repo / "pkg" / "lookalike_mod.py").write_text("OTHER = 99\n", encoding="utf-8")
        denied = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertNotEqual(denied.returncode, 0)
        ddata = json.loads(denied.stdout)
        self.assertEqual(ddata["verdict"], "FAIL")
        self.assertEqual(ddata["unauthorized_files"][0]["path"], "pkg/lookalike_mod.py")
        self.assertIn("out_of_scope", ddata["unauthorized_files"][0]["reason"])
        (repo / "pkg" / "lookalike_mod.py").write_text("OTHER = 2\n", encoding="utf-8")

        # Failing verification command -> FAIL with exact returncode + stderr tail
        (repo / "pkg" / "core_mod.py").write_text("VALUE = 999\n", encoding="utf-8")
        cmd_fail = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertEqual(cmd_fail.returncode, 1)
        fdata = json.loads(cmd_fail.stdout)
        self.assertEqual(fdata["verdict"], "FAIL")
        self.assertEqual(fdata["verification_results"][0]["returncode"], 1)
        self.assertIn("FAIL:", fdata["verification_results"][0]["stderr_tail"])

        # Missing / invalid contract -> fails closed with exit 2
        bad = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(repo / "nonexistent.json")],
            REPO,
        )
        self.assertEqual(bad.returncode, 2)

    def test_cli_dispatch_help_module_and_by_path(self):
        mod_help = self._run_cli([sys.executable, "-B", "-m", "tools.cosmos", "packet", "--help"], REPO)
        self.assertEqual(mod_help.returncode, 0, mod_help.stdout + mod_help.stderr)
        self.assertIn("cosmos packet", mod_help.stdout.lower())

        path_help = self._run_cli(
            [sys.executable, "-E", "-X", "utf8", "-B", str(REPO / "tools" / "cosmos_packet.py"), "--help"],
            REPO.parent,
        )
        self.assertEqual(path_help.returncode, 0, path_help.stdout + path_help.stderr)
        self.assertIn("cosmos packet", path_help.stdout.lower())

    def test_contract_and_verify_reject_traversal_and_absolute_paths_and_shell_false(self):
        repo, base_head = self._init_temp_repo()
        bad_cli_cases = [
            ["--allow", "../x.py"],
            ["--allow", "/abs/x.py"],
            ["--allow", "C:/abs/x.py"],
            ["--allow", "pkg/core_mod.py", "--deny", "../y.py"],
        ]
        for extra in bad_cli_cases:
            done = self._run_cli(
                [sys.executable, "-B", "-m", "tools.cosmos", "packet", "contract",
                 "--repo", str(repo), "--id", "F-901-bad", "--mode", "worker",
                 "--base", base_head, *extra],
                REPO,
            )
            self.assertEqual(done.returncode, 2, f"expected exit 2 for {extra}: {done.stdout}{done.stderr}")

        # Valid worker contract using an argv containing shell metacharacter '&'
        cmd = f'"{sys.executable}" -B -c "import sys; print(sys.argv[1])" ok&literal'
        create = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "contract",
             "--repo", str(repo), "--id", "F-901-shell", "--mode", "worker",
             "--base", base_head, "--allow", "pkg/core_mod.py", "--verify", cmd],
            REPO,
        )
        self.assertEqual(create.returncode, 0, create.stdout + create.stderr)
        contract_file = repo / ".cosmos" / "contracts" / "F-901-shell.json"

        verified = self._run_cli(
            [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
             "--repo", str(repo), "--contract", str(contract_file), "--json"],
            REPO,
        )
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        vdata = json.loads(verified.stdout)
        self.assertEqual(vdata["verdict"], "PASS")
        self.assertEqual(vdata["verification_results"][0]["stdout_tail"].strip(), "ok&literal")

        # Malformed JSON contracts with traversal or absolute patterns must fail closed (exit 2)
        base_contract = json.loads(contract_file.read_text(encoding="utf-8"))
        bad_json_cases = [
            {"write_allowlist": ["../x.py"], "out_of_scope": []},
            {"write_allowlist": ["/abs/x.py"], "out_of_scope": []},
            {"write_allowlist": ["C:/abs/x.py"], "out_of_scope": []},
            {"write_allowlist": ["pkg/core_mod.py"], "out_of_scope": ["../y.py"]},
        ]
        for idx, patch in enumerate(bad_json_cases):
            malformed = dict(base_contract, **patch)
            bad_path = repo / ".cosmos" / "contracts" / f"malformed-{idx}.json"
            bad_path.write_text(json.dumps(malformed), encoding="utf-8")
            bad_verify = self._run_cli(
                [sys.executable, "-B", "-m", "tools.cosmos", "packet", "verify",
                 "--repo", str(repo), "--contract", str(bad_path)],
                REPO,
            )
            self.assertEqual(bad_verify.returncode, 2, f"expected exit 2 for {patch}: {bad_verify.stdout}{bad_verify.stderr}")


if __name__ == "__main__":
    unittest.main()
