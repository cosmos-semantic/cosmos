"""LC1.24 tests for the sharded check runner: determinism, aggregation, progress.

Owned by worker S1 (sole owner). Scope:

* **Partition determinism** — ``sha256(test_id) mod N`` is a true partition:
  shard union equals the full population, no test is lost, none is
  double-counted, and the assignment is identical across processes and
  independent of discovery order or ``PYTHONHASHSEED``.
* **Aggregation equivalence** — merged counts equal serial counts, so
  ``ratchet_compare`` sees exactly what a serial run would have seen; an
  added failure can never hide behind aggregation.
* **Fail-closed sharding** — a timed-out, missing or tampered shard can only
  produce UNKNOWN; a shard worker can never carry a gate verdict.
* **``cosmos.run-progress/1``** — exact schema, atomic publication
  (temp file + ``os.replace``), historical p50/p95 expectations, and a stall
  clock that ticks cannot mask.

Integration tests build throwaway git repositories and run miniature
synthetic suites only. The real ``standard`` profile is never executed here.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from tools import cosmos_check_runner as runner

REPO_ROOT = Path(__file__).resolve().parents[2]

PASSING_MODULE = (
    "import unittest\n\n\nclass T{suffix}(unittest.TestCase):\n"
    + "".join(
        f"    def test_{index}{{suffix}}(self):\n        self.assertTrue(True)\n"
        for index in range(4)
    )
)

FAILING_MODULE = """
import unittest


class Failing(unittest.TestCase):
    def test_good(self):
        self.assertTrue(True)

    def test_bad(self):
        self.assertEqual(1, 2)
"""

ERRORING_MODULE = """
import unittest


class Erroring(unittest.TestCase):
    def test_raises(self):
        raise RuntimeError("boom")
"""

BROKEN_MODULE = "import definitely_missing_module_for_s1\n"

SLEEPING_MODULE = """
import time
import unittest


class Sleeper(unittest.TestCase):
    def test_sleeps(self):
        time.sleep(30)
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _discover_check(check_id: str = "unit", timeout: int = 120) -> dict:
    return {
        "id": check_id,
        "argv": ["{python}", "-m", "unittest", "discover", "-s", "tests", "-v"],
        "parser": "unittest",
        "timeout_seconds": timeout,
        "required": True,
    }


def _exit_code_check(check_id: str = "smoke", timeout: int = 60) -> dict:
    return {
        "id": check_id,
        "argv": ["{python}", "-c", "print('smoke ok')"],
        "parser": "exit-code",
        "timeout_seconds": timeout,
        "required": True,
    }


def build_repo(root: Path, tests: dict[str, str], checks: list[dict], *, profile_extra: dict | None = None) -> Path:
    """Create a minimal git repository with a test suite and a check policy."""
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "core.autocrlf", "false")
    (repo / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
    for name, content in tests.items():
        (repo / "tests" / name).write_text(content, encoding="utf-8")
    profile: dict = {"checks": checks}
    profile.update(profile_extra or {})
    policy = {"schema": runner.POLICY_SCHEMA, "profiles": {"standard": profile}}
    policy_path = repo / runner.POLICY_RELATIVE_PATH
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    policy_path.write_text(json.dumps(policy), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    return repo


def write_history(repo: Path, durations: list[float], profile: str = "standard", label: str = "historical") -> None:
    """Seed historical receipts so expected p50/p95 can be asserted."""
    directory = repo / runner.RECEIPTS_RELATIVE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    for index, duration in enumerate(durations):
        receipt = {
            "schema": runner.RECEIPT_SCHEMA,
            "policy": {"profile": profile},
            "checks": [{"id": "unit", "duration_seconds": duration}],
        }
        (directory / f"chk-{label}-{index}.json").write_text(json.dumps(receipt), encoding="utf-8")


class ShardTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-shard-s1-")
        self.tmp = Path(self._tmp.name)
        self.receipts = self.tmp / "receipts"

    def tearDown(self) -> None:
        repo = getattr(self, "repo", None)
        if repo is not None and repo.exists():
            subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True, check=False)
        self._tmp.cleanup()

    def run_checks(self, repo: Path, **kwargs) -> dict:
        kwargs.setdefault("receipts_dir", self.receipts)
        return runner.run_checks(repo, **kwargs)

    def make_repo(self, tests: dict[str, str], checks: list[dict], **kwargs) -> Path:
        self.repo = build_repo(self.tmp, tests, checks, **kwargs)
        return self.repo

    def progress_path(self, run_id: str) -> Path:
        return self.repo / runner.RUN_MONITOR_RELATIVE_DIR / f"{run_id}.progress.json"


# --------------------------------------------------------------------------- pure partition proofs


class PartitionTests(unittest.TestCase):
    IDS: ClassVar[list[str]] = [f"test_mod{index}.Case.test_{slot}" for index in range(30) for slot in range(6)]

    def test_partition_is_a_true_partition(self) -> None:
        buckets = runner.partition_population(self.IDS, 4)
        flat = [test_id for bucket in buckets for test_id in bucket]
        self.assertEqual(len(flat), len(set(self.IDS)))  # no double count
        self.assertEqual(sorted(flat), sorted(set(self.IDS)))  # no loss
        for bucket in buckets:
            self.assertTrue(set(bucket) <= set(self.IDS))

    def test_partition_is_order_independent_and_repeatable(self) -> None:
        first = runner.partition_population(self.IDS, 4)
        shuffled = list(reversed(self.IDS[::2])) + list(self.IDS[1::2])
        self.assertEqual(runner.partition_population(shuffled, 4), first)
        self.assertEqual(runner.partition_population(self.IDS, 4), first)

    def test_shard_index_matches_pinned_sha256_mod_n(self) -> None:
        # Pinned golden values: any change to the assignment algorithm is a
        # behavioural change to the sharding contract and must be deliberate.
        self.assertEqual(runner.shard_index_for("test_b.TB.test_bad", 4), 2)
        self.assertEqual(runner.shard_index_for("unittest.loader._FailedTest.test_broken", 4), 3)
        self.assertEqual(runner.shard_index_for("test_a.TA.test_a0", 2), 0)
        self.assertEqual(
            runner.shard_index_for("test_b.TB.test_bad", 4),
            int(hashlib.sha256(b"test_b.TB.test_bad").hexdigest(), 16) % 4,
        )

    def test_shard_assignment_is_identical_across_processes_and_hash_seeds(self) -> None:
        # Built-in hash() is randomised per process; sha256 must not be. Two
        # subprocesses with different PYTHONHASHSEED values must reproduce the
        # in-process assignment exactly.
        script = (
            "import json, sys\n"
            "sys.path.insert(0, sys.argv[2])\n"
            "from tools import cosmos_check_runner as r\n"
            "ids = json.load(open(sys.argv[1], encoding='utf-8'))\n"
            "print(json.dumps([r.shard_index_for(i, 4) for i in ids]))\n"
        )
        fd, ids_name = tempfile.mkstemp(prefix="s1-ids-", suffix=".json")
        os.close(fd)
        ids_file = Path(ids_name)
        ids_file.write_text(json.dumps(self.IDS), encoding="utf-8")
        try:
            in_process = [runner.shard_index_for(test_id, 4) for test_id in self.IDS]
            for seed in ("0", "12345"):
                env = dict(os.environ, PYTHONHASHSEED=seed)
                out = subprocess.run(
                    [sys.executable, "-c", script, str(ids_file), str(REPO_ROOT)],
                    capture_output=True, text=True, env=env, check=True,
                )
                self.assertEqual(json.loads(out.stdout), in_process, f"PYTHONHASHSEED={seed} diverged")
        finally:
            ids_file.unlink(missing_ok=True)

    def test_batches_union_to_the_shard_and_respect_the_ceiling(self) -> None:
        spec = runner.CheckSpec("unit", ("{python}", "-m", "unittest", "discover", "-s", "tests", "-v"), "unittest", 60)
        plan = runner.shardable_plan(spec)
        ids = [f"test_mod.Case.test_long_identifier_{index:04d}" for index in range(80)]
        batches = runner.build_batches(spec, plan, ids, max_chars=400)
        self.assertGreater(len(batches), 1)
        flat = [test_id for batch in batches for test_id in batch]
        self.assertEqual(flat, ids)  # ordered, no loss, no duplicate
        for batch in batches[:-1]:
            argv = runner.shard_argv(spec, plan, batch)
            self.assertLessEqual(sum(len(part) + 1 for part in argv), 400)


class ShardPlanTests(unittest.TestCase):
    def spec(self, argv: list[str], parser: str = "unittest") -> runner.CheckSpec:
        return runner.CheckSpec("unit", tuple(argv), parser, 60, True)

    def test_discover_check_is_shardable(self) -> None:
        plan = runner.shardable_plan(
            self.spec(["{python}", "-m", "unittest", "discover", "-s", "runtime/tests", "-p", "test_*.py", "-t", "runtime/tests", "-v"])
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan.start_dir, "runtime/tests")
        self.assertEqual(plan.pattern, "test_*.py")
        self.assertEqual(plan.top_level_dir, "runtime/tests")
        self.assertEqual(plan.flags, ("-v",))

    def test_defaults_mirror_unittest_defaults(self) -> None:
        plan = runner.shardable_plan(self.spec(["{python}", "-m", "unittest", "discover", "-s", "tests"]))
        self.assertEqual(plan.pattern, "test*.py")
        self.assertEqual(plan.top_level_dir, "tests")

    def test_unsupported_or_custom_argv_stays_serial(self) -> None:
        self.assertIsNone(runner.shardable_plan(self.spec(["{python}", "-m", "unittest", "discover", "-s", "tests", "-k", "slow"])))
        self.assertIsNone(runner.shardable_plan(self.spec(["{python}", "-m", "unittest", "discover"])))
        self.assertIsNone(runner.shardable_plan(self.spec(["{python}", "-m", "unittest", "runtime.tests.x"])))
        self.assertIsNone(runner.shardable_plan(self.spec(["{python}", "-c", "pass"], parser="exit-code")))
        self.assertIsNone(runner.shardable_plan(self.spec(["{python}", "-m", "pytest"], parser="pytest")))

    def test_shard_env_exposes_the_top_level_directory(self) -> None:
        plan = runner.shardable_plan(self.spec(["{python}", "-m", "unittest", "discover", "-s", "tests"]))
        env = runner.shard_env({"PYTHONPATH": "keep/me"}, Path("/w"), plan)
        top, _, rest = env["PYTHONPATH"].partition(os.pathsep)
        self.assertTrue(top.replace("\\", "/").endswith("/tests"))
        self.assertEqual(rest, "keep/me")
        # Serial discover puts the top-level dir first; so must we.
        self.assertTrue(env["PYTHONPATH"].startswith(top))


# --------------------------------------------------------------------------- aggregation equivalence


def component(spec: runner.CheckSpec, *, verdict: str = runner.PASS, failures: int = 0, errors: int = 0,
              tests_run: int | None = 5, failing: list[str] | None = None, reasons: list[str] | None = None,
              exit_code: int | None = 0, timed_out: bool = False) -> runner.CheckResult:
    return runner.CheckResult(
        id=spec.id, argv=list(spec.argv), parser=spec.parser, required=spec.required,
        verdict=verdict, exit_code=exit_code, duration_seconds=1.0, timed_out=timed_out,
        tests_run=tests_run, failures=failures, errors=errors, skipped=0,
        failing_tests=list(failing or []), reasons=list(reasons or []), output_tail="tail\n",
    )


SPEC = runner.CheckSpec("unit", ("{python}", "-m", "unittest", "discover", "-s", "tests", "-v"), "unittest", 60)


class AggregationTests(unittest.TestCase):
    def test_merge_sums_counts_and_unions_ids(self) -> None:
        a = component(SPEC, failures=2, errors=1, tests_run=6, failing=["m.C.test_a", "m.C.test_b"])
        b = component(SPEC, failures=1, errors=0, tests_run=4, failing=["n.D.test_c"])
        merged = runner.merge_check_results(SPEC, [a, b])
        self.assertEqual(merged.tests_run, 10)
        self.assertEqual(merged.failures, 3)
        self.assertEqual(merged.errors, 1)
        self.assertEqual(merged.failing_tests, ["m.C.test_a", "m.C.test_b", "n.D.test_c"])
        self.assertEqual(merged.verdict, runner.FAIL)
        self.assertEqual(merged.duration_seconds, 2.0)
        self.assertEqual(merged.argv, list(SPEC.argv))  # original check argv, not the batch argv

    def test_unmatched_counts_are_exactly_additive(self) -> None:
        # The ratchet bounds failures+errors - |named ids| per check. Because
        # shard id sets are disjoint, that quantity must survive aggregation
        # unchanged — otherwise an unidentified failure could hide behind the
        # merge.
        a = component(SPEC, failures=2, errors=0, tests_run=4, failing=["m.C.test_a"])          # unmatched 1
        b = component(SPEC, failures=1, errors=1, tests_run=4, failing=[])                      # unmatched 2
        merged = runner.merge_check_results(SPEC, [a, b])
        expected = runner._unmatched_counts(a.to_dict()) + runner._unmatched_counts(b.to_dict())
        self.assertEqual(expected, 3)
        self.assertEqual(runner._unmatched_counts(merged.to_dict()), expected)

    def test_merged_ratchet_equals_serial_ratchet(self) -> None:
        serial = [component(SPEC, failures=1, errors=1, tests_run=6, failing=["m.C.test_a", "n.D.test_c"])]
        shards = [
            component(SPEC, failures=1, errors=0, tests_run=3, failing=["m.C.test_a"]),
            component(SPEC, failures=0, errors=1, tests_run=3, failing=["n.D.test_c"]),
        ]
        baseline = {
            "receipt_id": "chk-baseline",
            "target": {"commit": "0" * 40},
            "checks": [{"id": "unit", "verdict": runner.PASS, "failing_tests": [], "failures": 0, "errors": 0, "required": True}],
        }
        serial_body = {"checks": [r.to_dict() for r in serial]}
        merged_body = {"checks": [runner.merge_check_results(SPEC, shards).to_dict()]}
        serial_ratchet = runner.ratchet_compare(serial_body, baseline)
        merged_ratchet = runner.ratchet_compare(merged_body, baseline)
        self.assertEqual(merged_ratchet, serial_ratchet)
        # The comparison is meaningful: it reports the same new failures.
        self.assertEqual(serial_ratchet["verdict"], runner.FAIL)
        self.assertEqual(sorted(serial_ratchet["new_failures"]["unit"]), ["m.C.test_a", "n.D.test_c"])

    def test_worst_verdict_wins_and_zero_tests_is_unknown(self) -> None:
        a = component(SPEC)
        b = component(SPEC, verdict=runner.UNKNOWN, tests_run=None, failures=None, errors=None, exit_code=None,
                      reasons=["could not parse unittest output (fail closed)"])
        c = component(SPEC, verdict=runner.FAIL, failures=1, tests_run=5, failing=["m.C.test_x"])
        self.assertEqual(runner.merge_check_results(SPEC, [a, a]).verdict, runner.PASS)
        self.assertEqual(runner.merge_check_results(SPEC, [a, b]).verdict, runner.UNKNOWN)
        self.assertEqual(runner.merge_check_results(SPEC, [a, c]).verdict, runner.FAIL)
        empty = component(SPEC, tests_run=0, failures=0, errors=0)
        zero = runner.merge_check_results(SPEC, [empty, empty])
        self.assertEqual(zero.verdict, runner.UNKNOWN)
        self.assertIn("zero tests ran (nothing verified)", zero.reasons)

    def test_missing_shard_result_fails_closed(self) -> None:
        placeholder = runner.unknown_component(SPEC, "shard 2/2 produced no readable result")
        self.assertEqual(placeholder.verdict, runner.UNKNOWN)
        merged = runner.merge_check_results(SPEC, [component(SPEC), placeholder])
        self.assertEqual(merged.verdict, runner.UNKNOWN)
        body = {"checks": [merged.to_dict()]}
        baseline = {"receipt_id": "b", "target": {"commit": "0" * 40},
                    "checks": [{"id": "unit", "verdict": runner.PASS, "failing_tests": [], "failures": 0, "errors": 0, "required": True}]}
        self.assertEqual(runner.ratchet_compare(body, baseline)["verdict"], runner.UNKNOWN)

    def test_empty_population_result_matches_serial_semantics(self) -> None:
        result = runner.empty_population_result(SPEC)
        self.assertEqual(result.verdict, runner.UNKNOWN)
        self.assertEqual(result.tests_run, 0)
        self.assertEqual(runner._unmatched_counts(result.to_dict()), 0)

    def test_payload_validation_rejects_tampering(self) -> None:
        from tools.cosmos_check_runner import Snapshot

        snapshot = Snapshot("WORKTREE", "a" * 40, "b" * 40, "a" * 40, False)
        good = {
            "schema": runner.SHARD_PAYLOAD_SCHEMA,
            "run_id": "run-1",
            "shard": {"index": 0, "count": 2},
            "target": {"commit": "a" * 40, "tree": "b" * 40},
            "policy": {"profile": "standard", "digest": "sha256:x"},
            "checks": [component(SPEC).to_dict()],
            "empty_checks": [],
            "tests_discovered": 5,
            "tests_completed": 5,
            "state_guard": {"watched": ".cosmos", "changed_paths": [], "changed_count": 0},
            "reasons": [],
        }
        reason, parsed = runner._validate_payload(
            good, shard_index=0, shard_count=2, snapshot=snapshot, profile="standard",
            run_id="run-1", expected_check_ids={"unit"}, expected_discovered=5,
        )
        self.assertIsNone(reason)
        self.assertIn("unit", parsed)

        def rejected(mutate) -> str:
            payload = copy.deepcopy(good)
            mutate(payload)
            reason, _ = runner._validate_payload(
                payload, shard_index=0, shard_count=2, snapshot=snapshot, profile="standard",
                run_id="run-1", expected_check_ids={"unit"}, expected_discovered=5,
            )
            self.assertIsNotNone(reason, payload)
            return reason

        self.assertIn("schema", rejected(lambda p: p.update(schema="wrong")))
        self.assertIn("run id", rejected(lambda p: p.update(run_id="run-2")))
        self.assertIn("shard identity", rejected(lambda p: p["shard"].update(index=1)))
        self.assertIn("target", rejected(lambda p: p["target"].update(commit="c" * 40)))
        self.assertIn("profile", rejected(lambda p: p["policy"].update(profile="quick")))
        self.assertIn("coverage", rejected(lambda p: p.update(empty_checks=["other"])))
        self.assertIn("discovered-count", rejected(lambda p: p.update(tests_discovered=4)))
        self.assertIn("completed-count", rejected(lambda p: p.update(tests_completed=4)))
        self.assertIn("state guard", rejected(lambda p: p["state_guard"].update(changed_count="many")))
        self.assertIn("malformed check entry", rejected(lambda p: p["checks"][0].pop("failing_tests")))
        self.assertIn("not an object", runner._validate_payload(
            ["nope"], shard_index=0, shard_count=2, snapshot=snapshot, profile="standard",
            run_id="run-1", expected_check_ids={"unit"}, expected_discovered=5)[0])


# --------------------------------------------------------------------------- live progress


class ProgressTests(unittest.TestCase):
    def test_percentiles_use_nearest_rank(self) -> None:
        values = [100.0, 200.0, 300.0]
        self.assertEqual(runner.percentile(values, 0.50), 200.0)
        self.assertEqual(runner.percentile(values, 0.95), 300.0)
        self.assertEqual(runner.percentile([42.0], 0.95), 42.0)
        self.assertIsNone(runner.percentile([], 0.5))

    def test_history_is_profile_scoped_and_corruption_tolerated(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s1-history-") as tmp:
            repo = Path(tmp)
            write_history(repo, [100.0, 300.0, 200.0])
            write_history(repo, [7.0], profile="quick", label="quick")
            directory = repo / runner.RECEIPTS_RELATIVE_DIR
            (directory / "chk-corrupt.json").write_text("{ not json", encoding="utf-8")
            (directory / "chk-noise.json").write_text(json.dumps({"schema": "other/1"}), encoding="utf-8")
            samples = runner.expected_durations(repo, "standard")
            self.assertEqual(sorted(samples), [100.0, 200.0, 300.0])
            self.assertEqual(runner.expected_percentiles(repo, "standard"), (200.0, 300.0))
            self.assertEqual(runner.expected_durations(repo, "nonexistent-profile"), [])

    def test_absent_history_yields_null_expectations(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s1-nohistory-") as tmp:
            self.assertEqual(runner.expected_percentiles(Path(tmp), "standard"), (None, None))

    def test_atomic_write_uses_temp_file_and_replace(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s1-atomic-") as tmp:
            target = Path(tmp) / "run-x.progress.json"
            payload = {"schema": runner.PROGRESS_SCHEMA, "run_id": "run-x"}
            with mock.patch("tools.cosmos_check_runner.os.replace", wraps=os.replace) as spy:
                self.assertTrue(runner._atomic_write_json(target, payload))
            self.assertTrue(spy.called)
            source = spy.call_args[0][0]
            self.assertNotEqual(Path(source), target)
            self.assertIn(".tmp", Path(source).name)
            self.assertTrue(str(source).startswith(str(target)))
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)
            leftovers = [p.name for p in Path(tmp).glob("*.tmp")]
            self.assertEqual(leftovers, [])
            # Failure is swallowed, never raised: progress is not a gate.
            with mock.patch("tools.cosmos_check_runner.os.replace", side_effect=OSError("disk full")):
                self.assertFalse(runner._atomic_write_json(Path(tmp) / "y.json", payload))

    def test_progress_document_has_the_exact_contract_schema(self) -> None:
        progress = runner.RunProgress(Path("/nowhere"), "run-1", "objective", "work-unit")
        document = progress.document()
        self.assertEqual(set(document), set(runner.PROGRESS_KEYS))
        self.assertEqual(document["schema"], "cosmos.run-progress/1")
        self.assertEqual(document["run_id"], "run-1")
        self.assertEqual(document["stall"], {"state": "ok", "since": None})
        with self.assertRaises(KeyError):
            progress.update(not_a_field=1)

    def test_stall_state_machine_and_budgets(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s1-stall-") as tmp:
            strict = runner.RunProgress(Path(tmp), "run-strict", "o", "w", expected_p50=100.0, expected_p95=200.0)
            self.assertEqual(strict.soft_budget, 200.0)   # stricter than the 300 s default
            self.assertEqual(strict.hard_budget, 600.0)   # bounded at 3 x soft
            lenient = runner.RunProgress(Path(tmp), "run-lenient", "o", "w")
            self.assertEqual(lenient.soft_budget, runner.SOFT_NO_PROGRESS_SECONDS)
            self.assertEqual(lenient.hard_budget, runner.HARD_STALL_SECONDS)
            self.assertLessEqual(lenient.hard_budget, runner.HARD_STALL_SECONDS)

            strict._last_progress = time.monotonic() - (strict.soft_budget - 1)
            self.assertEqual(strict.document()["stall"]["state"], "ok")
            strict._last_progress = time.monotonic() - (strict.soft_budget + 1)
            soft = strict.document()
            self.assertEqual(soft["stall"]["state"], "soft")
            self.assertIsNotNone(soft["stall"]["since"])
            self.assertTrue(soft["next_action"].startswith("diagnose"), soft["next_action"])
            strict._last_progress = time.monotonic() - (strict.hard_budget + 1)
            hard = strict.document()
            self.assertEqual(hard["stall"]["state"], "hard")
            self.assertTrue(hard["next_action"].startswith("stall hard"), hard["next_action"])
            self.assertIn(str(strict.pid), hard["next_action"])

    def test_periodic_writes_do_not_advance_the_stall_clock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s1-tick-") as tmp:
            progress = runner.RunProgress(Path(tmp), "run-tick", "o", "w")
            progress._last_progress = time.monotonic() - (runner.SOFT_NO_PROGRESS_SECONDS + 5)
            idle_since = progress.document()["last_progress_at"]
            progress.write(force=True)  # a tick refreshes elapsed/cpu, not progress
            written = json.loads((Path(tmp) / "run-tick.progress.json").read_text(encoding="utf-8"))
            self.assertEqual(written["stall"]["state"], "soft")
            self.assertEqual(written["last_progress_at"], idle_since)

    def test_cpu_percent_samples_without_raising(self) -> None:
        cache: dict[int, tuple[float, float]] = {}
        first = runner._cpu_percent(os.getpid(), cache)
        self.assertIsNone(first)  # no delta yet
        deadline = time.monotonic() + 0.2
        while time.monotonic() < deadline:  # burn CPU so the delta is real
            sum(range(10_000))
        second = runner._cpu_percent(os.getpid(), cache)
        self.assertTrue(second is None or (isinstance(second, float) and second >= 0))
        self.assertIsNone(runner._cpu_percent(None, cache))
        self.assertIsNone(runner._cpu_percent(2**22, cache))  # dead pid -> None, never raises

    def test_line_progress_names_tests_like_the_parsers(self) -> None:
        self.assertEqual(runner.line_progress("test_ok (tests.test_sample.T) ... ok", "unittest"),
                         ("tests.test_sample.T.test_ok", False))
        self.assertEqual(runner.line_progress("test_bad (tests.test_sample.T) ... FAIL", "unittest"),
                         ("tests.test_sample.T.test_bad", True))
        self.assertEqual(runner.line_progress("test_raises (tests.test_sample.T) ... ERROR", "unittest"),
                         ("tests.test_sample.T.test_raises", True))
        self.assertEqual(runner.line_progress("test_skip (tests.test_sample.T) ... skipped 'reason'", "unittest"),
                         ("tests.test_sample.T.test_skip", False))
        self.assertEqual(
            runner.line_progress("repository .cosmos unchanged (cosmos pollution guard) ... ERROR", "unittest"),
            ("cosmos pollution guard.repository .cosmos unchanged", True),
        )
        self.assertEqual(runner.line_progress("tests/test_x.py::test_one PASSED [100%]", "pytest"),
                         ("tests/test_x.py::test_one", False))
        self.assertEqual(runner.line_progress("tests/test_x.py::test_two FAILED [100%]", "pytest"),
                         ("tests/test_x.py::test_two", True))
        self.assertEqual(runner.line_progress("something else entirely", "unittest"), (None, False))

    def test_child_events_aggregate_without_masking_stalls(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s1-events-") as tmp:
            progress = runner.RunProgress(Path(tmp), "run-agg", "o", "w")
            state: dict[int, dict] = {}
            base = {
                "schema": runner.PROGRESS_SCHEMA, "check": "unit", "worktree": "/w1",
                "cpu_percent": 42.0, "failures_so_far": ["m.C.test_bad"],
            }
            runner._merge_child_event({**base, "shard": "1/2", "tests_completed": 3, "current_test": "t3"}, state, progress)
            runner._merge_child_event({**base, "shard": "2/2", "tests_completed": 2, "current_test": "t9"}, state, progress)
            document = progress.document()
            self.assertEqual(document["tests_completed"], 5)  # summed across shards
            self.assertEqual(document["failures_so_far"], ["m.C.test_bad"])
            self.assertEqual(document["cpu_percent"], 42.0)
            self.assertEqual(document["shard"], "2/2")
            # A worker that keeps ticking with no new test must not reset idle.
            progress._last_progress = time.monotonic() - (runner.SOFT_NO_PROGRESS_SECONDS + 10)
            runner._merge_child_event({**base, "shard": "1/2", "tests_completed": 3, "current_test": "t3"}, state, progress)
            self.assertEqual(progress.document()["stall"]["state"], "soft")
            # Real motion does reset it.
            runner._merge_child_event({**base, "shard": "1/2", "tests_completed": 4, "current_test": "t4"}, state, progress)
            self.assertEqual(progress.document()["stall"]["state"], "ok")
            self.assertEqual(progress.document()["tests_completed"], 6)


# --------------------------------------------------------------------------- configuration guards


class ConfigGuardTests(unittest.TestCase):
    def test_shard_spec_parsing(self) -> None:
        self.assertEqual(runner._parse_shard_arg("1/4"), (0, 4))
        self.assertEqual(runner._parse_shard_arg("4/4"), (3, 4))
        import argparse

        for bad in ("0/4", "5/4", "4", "a/b", "1/0"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=bad):
                runner._parse_shard_arg(bad)

    def test_shard_worker_cannot_gate(self) -> None:
        with self.assertRaises(runner.CheckRunnerConfigError):
            runner.run_checks("nowhere", shard=(0, 2), gate="ratchet", baseline={"checks": []})
        with self.assertRaises(runner.CheckRunnerConfigError):
            runner.run_checks("nowhere", shard=(0, 2), shards=2)
        with self.assertRaises(runner.CheckRunnerConfigError):
            runner.run_checks("nowhere", shard=(4, 4))

    def test_worker_only_flags_require_a_shard(self) -> None:
        with self.assertRaises(runner.CheckRunnerConfigError):
            runner.run_checks("nowhere", population_path="pop.json")
        with self.assertRaises(runner.CheckRunnerConfigError):
            runner.run_checks("nowhere", progress_protocol=True)
        with self.assertRaises(runner.CheckRunnerConfigError):
            runner.run_checks("nowhere", result_out="out.json")
        with self.assertRaises(runner.CheckRunnerConfigError):
            runner.run_checks("nowhere", shards=0)

    def test_malformed_profile_shards_is_a_config_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s1-policy-") as tmp:
            path = Path(tmp) / "policy.json"
            for bad in ("4", 0, True, -1):
                path.write_text(json.dumps({
                    "schema": runner.POLICY_SCHEMA,
                    "profiles": {"standard": {"shards": bad, "checks": [
                        {"id": "x", "argv": ["{python}", "-c", "pass"], "parser": "exit-code",
                         "timeout_seconds": 5, "required": True}]}},
                }), encoding="utf-8")
                with self.assertRaises(runner.CheckRunnerConfigError, msg=repr(bad)):
                    runner.load_policy_full(path, "standard")
            # Backward compatible: no shards key means serial.
            path.write_text(json.dumps({
                "schema": runner.POLICY_SCHEMA,
                "profiles": {"standard": {"checks": [
                    {"id": "x", "argv": ["{python}", "-c", "pass"], "parser": "exit-code",
                     "timeout_seconds": 5, "required": True}]}},
            }), encoding="utf-8")
            _checks, _digest, meta = runner.load_policy_full(path, "standard")
            self.assertEqual(meta["shards"], 1)
            self.assertEqual(runner.load_policy(path, "standard")[1], _digest)


# --------------------------------------------------------------------------- integration


class ShardedRunTests(ShardTestBase):
    SUITE: ClassVar[dict[str, str]] = {
        "test_mod_a.py": PASSING_MODULE.format(suffix="A"),
        "test_mod_b.py": PASSING_MODULE.format(suffix="B"),
        "test_fail.py": FAILING_MODULE,
        "test_error.py": ERRORING_MODULE,
        "test_broken.py": BROKEN_MODULE,
    }

    def test_sharded_run_equals_serial_run_and_ratchets_identically(self) -> None:
        repo = self.make_repo(self.SUITE, [_discover_check(), _exit_code_check()])
        write_history(repo, [100.0, 300.0, 200.0])  # expected p50/p95 must surface

        serial = self.run_checks(repo, shards=1, run_id="run-serial")
        sharded = self.run_checks(repo, shards=2, shard_grace_seconds=90, run_id="run-sharded")

        # Same checks, same tests, same verdicts, same ids, same order.
        self.assertEqual([c["id"] for c in sharded["checks"]], [c["id"] for c in serial["checks"]])
        comparable = ("verdict", "tests_run", "failures", "errors", "skipped", "failing_tests", "required", "parser", "argv")
        for serial_check, sharded_check in zip(serial["checks"], sharded["checks"]):
            for key in comparable:
                self.assertEqual(
                    {k: v for k, v in serial_check.items() if k in comparable}[key],
                    {k: v for k, v in sharded_check.items() if k in comparable}[key],
                    f"{key} differs for {serial_check['id']}",
                )
        self.assertEqual(serial["verdict"], sharded["verdict"])
        self.assertEqual(serial["state_guard"]["changed_count"], 0)
        self.assertEqual(sharded["state_guard"]["changed_count"], 0)

        # The sharding block is honest evidence about what happened.
        block = sharded["sharding"]
        self.assertTrue(block["enabled"])
        self.assertEqual(block["count"], 2)
        self.assertEqual(block["algorithm"], "sha256-mod-n")
        self.assertEqual(block["fallback"], [])
        self.assertNotIn("problems", block)
        self.assertEqual(block["tests_discovered"], serial["checks"][0]["tests_run"])
        self.assertEqual(sorted(shard["index"] for shard in block["shards"]), [0, 1])

        # Aggregation equivalence: identical ratchet output on identical inputs.
        baseline = copy.deepcopy(serial)
        baseline["receipt_id"] = "chk-baseline"
        for check in baseline["checks"]:
            check.update(failing_tests=[], failures=0, errors=0)
        serial_ratchet = runner.ratchet_compare(serial, baseline)
        sharded_ratchet = runner.ratchet_compare(sharded, baseline)
        self.assertEqual(sharded_ratchet, serial_ratchet)
        self.assertEqual(serial_ratchet["verdict"], runner.FAIL)
        self.assertTrue(serial_ratchet["new_failures"])

        # Full per-check logs survive aggregation: the parent concatenates the
        # shard payloads' captured output, so diagnosis material for every
        # shard exists for sharded runs exactly as for serial ones.
        logs_dir = self.receipts / sharded["receipt_id"]
        full_log = (logs_dir / "unit.full.log").read_text(encoding="utf-8")
        for fragment in ("test_fail.Failing", "test_error.Erroring", "unittest.loader._FailedTest.test_broken"):
            self.assertIn(fragment, full_log)
        self.assertTrue((logs_dir / "smoke.full.log").exists())

        # The published progress file carries the exact contract schema.
        document = json.loads(self.progress_path("run-sharded").read_text(encoding="utf-8"))
        self.assertEqual(set(document), set(runner.PROGRESS_KEYS))
        self.assertEqual(document["schema"], runner.PROGRESS_SCHEMA)
        self.assertEqual(document["run_id"], "run-sharded")
        self.assertEqual(document["phase"], "done")
        self.assertEqual(document["expected_p50_s"], 200.0)
        self.assertEqual(document["expected_p95_s"], 300.0)
        self.assertEqual(document["tests_discovered"], block["tests_discovered"])
        self.assertEqual(document["tests_completed"], block["tests_discovered"])
        self.assertEqual(document["stall"], {"state": "ok", "since": None})
        self.assertEqual(document["objective"], f"verify standard profile @ {sharded['target']['commit'][:12]}")
        expected_failures = set(serial["checks"][0]["failing_tests"])
        self.assertTrue(expected_failures <= set(document["failures_so_far"]), document["failures_so_far"])
        monitor_dir = repo / runner.RUN_MONITOR_RELATIVE_DIR
        self.assertEqual([p.name for p in monitor_dir.glob("*.tmp")], [])
        # Serial progress was published too, under its own run id.
        self.assertTrue(self.progress_path("run-serial").exists())

    def test_sharded_ratchet_gate_and_json_over_the_cli(self) -> None:
        repo = self.make_repo({"test_mod_a.py": PASSING_MODULE.format(suffix="A")}, [_discover_check()])
        baseline = self.run_checks(repo, shards=2, shard_grace_seconds=90, run_id="run-base")
        self.assertEqual(baseline["verdict"], runner.PASS)
        baseline_path = self.receipts / f"{baseline['receipt_id']}.json"

        (repo / "tests" / "test_regression.py").write_text(
            "import unittest\n\n\nclass Regression(unittest.TestCase):\n    def test_new_failure(self):\n        self.fail('regressed')\n",
            encoding="utf-8",
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "regression")

        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            code = runner.main([
                "run", "--repo", str(repo), "--gate", "ratchet", "--baseline", str(baseline_path),
                "--shards", "2", "--shard-grace", "90", "--json", "--run-id", "run-cli",
            ])
        self.assertEqual(code, 1, sink.getvalue())
        receipt = json.loads(sink.getvalue())
        self.assertEqual(receipt["schema"], runner.RECEIPT_SCHEMA)
        self.assertEqual(receipt["gate"], "ratchet")
        self.assertEqual(receipt["gate_verdict"], runner.FAIL)
        new_failures = receipt["ratchet"]["new_failures"].get("unit", [])
        self.assertTrue(any("test_new_failure" in name for name in new_failures), new_failures)
        ok, _message = runner.verify_receipt(receipt)
        self.assertTrue(ok)

    def test_sharded_timeout_is_unknown_not_pass(self) -> None:
        repo = self.make_repo({"test_sleep.py": SLEEPING_MODULE}, [_discover_check(timeout=2)])
        receipt = self.run_checks(repo, shards=2, shard_grace_seconds=90, run_id="run-timeout")
        self.assertEqual(receipt["verdict"], runner.UNKNOWN)
        check = receipt["checks"][0]
        self.assertTrue(check["timed_out"])
        self.assertTrue(any("timed out after 2s" in reason for reason in check["reasons"]), check["reasons"])
        self.assertTrue(receipt["sharding"]["enabled"])

    def test_shard_worker_writes_a_payload_and_never_a_receipt(self) -> None:
        tests = {"test_mod_a.py": PASSING_MODULE.format(suffix="A")}
        repo = self.make_repo(tests, [_discover_check()])
        result_out = self.tmp / "shard-payload.json"
        payload = self.run_checks(repo, shard=(0, 2), result_out=result_out, run_id="run-worker")

        self.assertEqual(payload["schema"], runner.SHARD_PAYLOAD_SCHEMA)
        self.assertEqual(payload["shard"], {"index": 0, "count": 2})
        self.assertNotIn("receipt_id", payload)
        self.assertNotIn("gate_verdict", payload)
        self.assertNotIn("verdict", payload)
        self.assertEqual(list(self.receipts.glob("*.json")), [])  # no receipt was sealed
        self.assertTrue(result_out.exists())
        on_disk = json.loads(result_out.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["schema"], runner.SHARD_PAYLOAD_SCHEMA)

        # The worker ran exactly its own slice of the population.
        population = [f"test_mod_a.TA.test_{slot}A" for slot in range(4)]
        expected_bucket = runner.partition_population(population, 2)[0]
        self.assertEqual(payload["tests_discovered"], len(expected_bucket))
        self.assertEqual(payload["tests_completed"], len(expected_bucket))
        self.assertEqual(payload["empty_checks"], [])
        self.assertEqual(payload["state_guard"]["changed_count"], 0)
        # Its own progress file was published (file mode, not protocol mode).
        self.assertTrue(self.progress_path("run-worker").exists())


if __name__ == "__main__":
    unittest.main()
