"""Regression tests for W1a.03 (World graph never rebuilt) and W1a.04 (commit capture).

Every test uses a throwaway Git repository; nothing reads the host's real .cosmos.
"""
from __future__ import annotations

import copy
import hashlib
import json
from tools import cosmos_proc as subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tools.cosmos15_operator import bootstrap_developer_project
from tools.cosmos_developer_world import MANAGED_EXTENSION, refresh_project_world
from tools.reference_repository_projection import stable_cosmos_ref

REPO_ROOT = Path(__file__).resolve().parents[2]
PREBUILT_ARTIFACTS = 40


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _managed_kind(record: dict) -> str | None:
    info = (record.get("extensions") or {}).get(MANAGED_EXTENSION) or {}
    return info.get("kind") if info.get("managed") else None


# The LC1.18 post-commit githook spawns a DETACHED
# ``cosmos_capability_health.py --refresh-async`` child whose probe grandchild
# inherits the open ``.cosmos/health/refresh-async.out`` handle under the test's
# TEMP fixture root and holds it (~39-47s, bounded) until it exits, so
# TemporaryDirectory cleanup on Windows dies with ``PermissionError [WinError 32]``.
REFRESH_OUT_FILES = (
    Path(".cosmos") / "health" / "session-start-refresh-async.out",
    Path(".cosmos") / "health" / "refresh-async.out",
)
# Safety net, not the expected wait: the loop returns the moment the child
# releases its handle (the child itself is bounded: 21 probes x 15s hard cap).
REFRESH_CHILD_TIMEOUT_SECONDS = 120.0


def _reap_detached_refresh(root: Path, timeout: float = REFRESH_CHILD_TIMEOUT_SECONDS) -> None:
    """Wait for the detached capability-refresh child to release `root` before teardown.

    Root-cause fix, not a retry mask: a successful delete of the ``.out`` file
    proves every handle on it is closed, which only happens once the child that
    inherited it has exited (probe pattern adapted from
    ``test_assurance_spine_c2._reap_out_file``). When no child was spawned the
    files are absent and this returns immediately.
    """
    outputs = [root / rel for rel in REFRESH_OUT_FILES]
    deadline = time.monotonic() + timeout
    while True:
        held = []
        for out in outputs:
            try:
                out.unlink(missing_ok=True)
            except OSError:
                held.append(out)
        if not held:
            return
        if time.monotonic() >= deadline:
            raise AssertionError(
                "detached capability-refresh child still holds "
                + ", ".join(str(p) for p in held)
                + f" after {timeout:.0f}s; the child is bounded (~47s typical, 21 probes x 15s "
                "hard cap) so exceeding this bound is a hang to surface, not to mask"
            )
        time.sleep(0.2)


def _load_graph(root: Path) -> list[dict]:
    return json.loads((root / ".cosmos" / "graph.json").read_text(encoding="utf-8"))


class TempRepoMixin:
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-refresh-capture-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        # addCleanup is LIFO: registered after temp.cleanup, this runs FIRST, so
        # the detached LC1.18 refresh child has released the fixture root before
        # rmtree (WinError 32 otherwise when a githook test spawned one).
        self.addCleanup(_reap_detached_refresh, root)
        (root / "docs").mkdir(parents=True)
        (root / "src").mkdir(parents=True)
        _git(root, "init", "-q")
        _git(root, "config", "user.name", "Cosmos Test")
        _git(root, "config", "user.email", "cosmos@example.invalid")
        _git(root, "config", "core.autocrlf", "false")
        (root / "README.md").write_text("# Sample\n\nA sample project.\n", encoding="utf-8")
        (root / "src" / "app.py").write_text("READY = True\n", encoding="utf-8")
        (root / "docs" / "STATUS.md").write_text(
            "# Status\n\n**Next:** Ship the first slice.\n", encoding="utf-8"
        )
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", "initial")
        return root

    def make_prebuilt_pack(self, root: Path, *, extra_records: list[dict] | None = None) -> list[dict]:
        """Attach the repo, then reshape graph.json into a prebuilt environment pack.

        Mirrors the real Cosmos pack: many unmanaged records, zero managed records,
        and no software.source_tree artifact.
        """
        bootstrap_developer_project(root, name="Sample Project")
        graph_path = root / ".cosmos" / "graph.json"
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        source_tree = next(r for r in graph if r.get("artifact_type") == "software.source_tree")
        graph = [
            r for r in graph
            if r.get("id") != source_tree["id"] and r.get("target") != source_tree["id"]
        ]
        for index in range(PREBUILT_ARTIFACTS):
            node = copy.deepcopy(source_tree)
            node["id"] = stable_cosmos_ref(f"test-prebuilt-pack:artifact:{index}")
            node["display_name"] = f"Prebuilt artifact {index}"
            node["artifact_type"] = "project.document"
            graph.append(node)
        graph.extend(extra_records or [])
        graph_path.write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")
        self.assertGreater(len(graph), 30)
        self.assertFalse(any(_managed_kind(r) for r in graph))
        return graph


class PrebuiltPackRefreshTests(TempRepoMixin, unittest.TestCase):
    def test_prebuilt_pack_is_preserved_and_managed_projection_is_merged(self):
        root = self.make_repo()
        prebuilt = self.make_prebuilt_pack(root)

        result = refresh_project_world(root)
        self.assertTrue(result["refreshed"])

        graph = _load_graph(root)
        by_id = {r["id"]: r for r in graph}
        for record in prebuilt:
            self.assertIn(record["id"], by_id, "prebuilt record was dropped")
            self.assertEqual(by_id[record["id"]], record, "prebuilt record was altered")

        managed_artifacts = {
            (r.get("extensions") or {})[MANAGED_EXTENSION].get("source_path")
            for r in graph if _managed_kind(r) == "artifact"
        }
        for path in ("README.md", "src/app.py", "docs/STATUS.md"):
            self.assertIn(path, managed_artifacts)

        tasks = [r for r in graph if _managed_kind(r) == "current_task"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["objective"], "Ship the first slice.")

        # The pack had no source tree: the projection supplies exactly one managed anchor.
        source_trees = [r for r in graph if r.get("artifact_type") == "software.source_tree"]
        self.assertEqual(len(source_trees), 1)
        self.assertEqual(_managed_kind(source_trees[0]), "repository_anchor")
        self.assertEqual(result["repository_ref"], source_trees[0]["id"])
        self.assertEqual(result["preserved_record_count"], len(prebuilt))
        self.assertEqual(result["base_graph_validation_errors"], [])

    def test_second_refresh_replaces_managed_records_without_duplicates(self):
        root = self.make_repo()
        prebuilt = self.make_prebuilt_pack(root)
        refresh_project_world(root)
        first_graph = _load_graph(root)

        unchanged = refresh_project_world(root)
        self.assertFalse(unchanged["refreshed"], "fast path must skip an unchanged fingerprint")
        self.assertEqual(_load_graph(root), first_graph)

        (root / "docs" / "STATUS.md").write_text(
            "# Status\n\n**Next:** Ship the second slice.\n", encoding="utf-8"
        )
        (root / "src" / "new_module.py").write_text("VALUE = 2\n", encoding="utf-8")
        second = refresh_project_world(root)
        self.assertTrue(second["refreshed"])

        graph = _load_graph(root)
        ids = [r["id"] for r in graph]
        self.assertEqual(len(ids), len(set(ids)), "refresh duplicated records")
        by_id = {r["id"]: r for r in graph}
        for record in prebuilt:
            self.assertEqual(by_id.get(record["id"]), record)

        tasks = [r for r in graph if _managed_kind(r) == "current_task"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["objective"], "Ship the second slice.")
        artifact_paths = [
            r["extensions"][MANAGED_EXTENSION]["source_path"]
            for r in graph if _managed_kind(r) == "artifact"
        ]
        self.assertEqual(len(artifact_paths), len(set(artifact_paths)))
        self.assertIn("src/new_module.py", artifact_paths)
        self.assertEqual(
            sum(1 for r in graph if r.get("artifact_type") == "software.source_tree"), 1
        )
        self.assertEqual(len(graph), len(prebuilt) + second["managed_record_count"])

    def test_legacy_state_with_current_fingerprint_still_projects(self):
        """A state file written by the old prebuilt-pack branch must not pin the frozen graph."""
        root = self.make_repo()
        prebuilt = self.make_prebuilt_pack(root)
        refresh_project_world(root)
        state_path = root / ".cosmos" / "project-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        # Simulate the pre-W1a.03 outcome: same fingerprint, unversioned, graph never projected.
        state.pop("projection_version")
        state_path.write_text(json.dumps(state), encoding="utf-8")
        (root / ".cosmos" / "graph.json").write_text(json.dumps(prebuilt), encoding="utf-8")

        result = refresh_project_world(root)
        self.assertTrue(result["refreshed"])
        self.assertTrue(any(_managed_kind(r) == "current_task" for r in _load_graph(root)))

        # Managed records removed behind an up-to-date state are also re-projected.
        (root / ".cosmos" / "graph.json").write_text(json.dumps(prebuilt), encoding="utf-8")
        again = refresh_project_world(root)
        self.assertTrue(again["refreshed"])

    def test_preexisting_pack_defects_are_surfaced_not_fatal(self):
        root = self.make_repo()
        dangling = {
            "id": stable_cosmos_ref("test-prebuilt-pack:dangling-edge"),
            "schema": "cosmos.edge/1",
            "record_type": "edge",
            "authority": {"class": "cosmos"},
            "provenance": [{"relation": "created_by", "source": {"system": "cosmos", "uri": "test"}}],
            "temporal": {"created_at": "2026-09-01T00:00:00Z"},
            "relation_type": "core.references",
            "source": stable_cosmos_ref("test-prebuilt-pack:artifact:0"),
            "target": stable_cosmos_ref("test-prebuilt-pack:missing-node"),
        }
        prebuilt = self.make_prebuilt_pack(root, extra_records=[dangling])
        result = refresh_project_world(root)
        self.assertTrue(result["refreshed"])
        self.assertTrue(result["base_graph_validation_errors"])
        self.assertTrue(any(r["id"] == dangling["id"] for r in _load_graph(root)))
        self.assertGreater(len(_load_graph(root)), len(prebuilt))


def _hook_status(root: Path) -> dict:
    return json.loads((root / ".cosmos" / "hook-status.json").read_text(encoding="utf-8"))


def _commit_events(root: Path, sha: str) -> list[dict]:
    return [
        r for r in _load_graph(root)
        if r.get("node_type") == "event"
        and r.get("event_type") == "git.commit"
        and (r.get("payload") or {}).get("commit_sha") == sha
    ]


class CaptureHookTests(TempRepoMixin, unittest.TestCase):
    def setUp(self):
        from tools import cosmos_capture_hook

        self.hook = cosmos_capture_hook

    def commit_change(self, root: Path, name: str = "src/change.py") -> str:
        (root / name).write_text("CHANGED = True\n", encoding="utf-8")
        _git(root, "add", name)
        _git(root, "commit", "-q", "-m", f"change {name}")
        return _git(root, "rev-parse", "HEAD")

    def isolate_hooks(self, root: Path) -> Path:
        hooks = root.parent / "hooks"
        hooks.mkdir(exist_ok=True)
        _git(root, "config", "core.hooksPath", hooks.as_posix())
        return hooks

    def test_capture_succeeds_on_projected_prebuilt_graph(self):
        root = self.make_repo()
        self.isolate_hooks(root)
        prebuilt = self.make_prebuilt_pack(root)
        refresh_project_world(root)
        sha = self.commit_change(root)

        code = self.hook.main(["--repo", str(root), "--hook", "post-commit"])
        self.assertEqual(code, self.hook.EX_OK)
        events = _commit_events(root, sha)
        self.assertEqual(len(events), 1)
        source_tree = next(r for r in _load_graph(root) if r.get("artifact_type") == "software.source_tree")
        self.assertEqual(events[0]["subject_refs"], [source_tree["id"]])
        status = _hook_status(root)
        self.assertEqual(status["status"], "ok")
        self.assertEqual(status["hooks"]["post-commit"]["status"], "ok")

        # Idempotent, and a later refresh keeps the captured event and the pack.
        self.assertEqual(self.hook.main(["--repo", str(root), "--hook", "post-commit"]), 0)
        self.assertEqual(len(_commit_events(root, sha)), 1)
        (root / "docs" / "NOTES.md").write_text("# Notes\n", encoding="utf-8")
        refresh_project_world(root)
        self.assertEqual(len(_commit_events(root, sha)), 1)
        ids = {r["id"] for r in _load_graph(root)}
        self.assertTrue(all(r["id"] in ids for r in prebuilt))

    def test_capture_projects_missing_source_tree_anchor_instead_of_refusing(self):
        root = self.make_repo()
        self.isolate_hooks(root)
        self.make_prebuilt_pack(root)  # no source tree, never refreshed
        sha = self.commit_change(root)
        code = self.hook.main(["--repo", str(root), "--hook", "post-commit"])
        self.assertEqual(code, self.hook.EX_OK)
        self.assertEqual(len(_commit_events(root, sha)), 1)
        self.assertEqual(_hook_status(root)["status"], "ok")

    def test_missing_graph_records_non_ok_status(self):
        root = self.make_repo()
        self.isolate_hooks(root)
        bootstrap_developer_project(root, name="Sample Project")
        (root / ".cosmos" / "graph.json").unlink()
        code = self.hook.main(["--repo", str(root), "--hook", "post-commit"])
        self.assertEqual(code, self.hook.EX_NO_GRAPH)
        status = _hook_status(root)
        self.assertEqual(status["status"], "broken")
        self.assertIn("EX_NO_GRAPH", status["hooks"]["post-commit"]["reason"])

    def test_malformed_graph_records_non_ok_status(self):
        root = self.make_repo()
        self.isolate_hooks(root)
        bootstrap_developer_project(root, name="Sample Project")
        (root / ".cosmos" / "graph.json").write_text("{not json", encoding="utf-8")
        code = self.hook.main(["--repo", str(root), "--hook", "post-commit"])
        self.assertEqual(code, self.hook.EX_MALFORMED)
        status = _hook_status(root)
        self.assertEqual(status["status"], "broken")
        self.assertIn("EX_MALFORMED", status["reason"])

    def test_later_success_of_another_hook_does_not_mask_failure(self):
        root = self.make_repo()
        (root / ".cosmos").mkdir()
        self.hook.record_hook_status(str(root), "post-commit", "broken", "capture failed")
        self.hook.record_hook_status(str(root), "post-checkout", "ok")
        status = _hook_status(root)
        self.assertEqual(status["status"], "broken")
        self.assertIn("post-commit", status["reason"])
        self.hook.record_hook_status(str(root), "post-commit", "ok")
        self.assertEqual(_hook_status(root)["status"], "ok")


ABSOLUTE_PATH_RE = __import__("re").compile(r"(?i)(\b[a-z]:[\\/])|(/Users/)|(/home/)|Harvey")


class HookScriptTests(TempRepoMixin, unittest.TestCase):
    def test_hook_scripts_have_no_absolute_paths_and_match_templates(self):
        from tools.cosmos15_operator import _GITHOOK_TEMPLATES

        self.assertEqual(set(_GITHOOK_TEMPLATES), {"pre-commit", "post-commit", "post-checkout", "post-merge", "pre-push", "commit-msg"})
        for name, body in _GITHOOK_TEMPLATES.items():
            self.assertIsNone(ABSOLUTE_PATH_RE.search(body), f"{name} template bakes in a path")
            installed = (REPO_ROOT / ".githooks" / name).read_text(encoding="utf-8").replace("\r\n", "\n")
            self.assertEqual(installed, body, f".githooks/{name} drifted from its template")
            self.assertIn("git rev-parse --show-toplevel", body)
            self.assertIn("hook-status.json", body)

    def install_hook(self, root: Path, name: str) -> None:
        from tools.cosmos15_operator import _GITHOOK_TEMPLATES

        hooks = root.parent / "hooks"
        hooks.mkdir(exist_ok=True)
        path = hooks / name
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_GITHOOK_TEMPLATES[name])
        path.chmod(0o755)
        _git(root, "config", "core.hooksPath", hooks.as_posix())

    def hook_env(self, tools_root: Path) -> dict:
        import os
        import sys

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["COSMOS_PYTHON"] = sys.executable
        env["COSMOS_TOOLS_ROOT"] = tools_root.as_posix()
        return env

    def git_commit(self, root: Path, env: dict, name: str) -> subprocess.CompletedProcess:
        (root / name).write_text("X = 1\n", encoding="utf-8")
        _git(root, "add", name)
        return subprocess.run(
            ["git", "-C", str(root), "commit", "-q", "-m", f"add {name}"],
            capture_output=True, text=True, env=env,
        )

    def test_post_commit_hook_captures_and_records_ok(self):
        root = self.make_repo()
        self.install_hook(root, "post-commit")
        self.make_prebuilt_pack(root)
        refresh_project_world(root)
        done = self.git_commit(root, self.hook_env(REPO_ROOT), "src/hooked.py")
        self.assertEqual(done.returncode, 0, done.stderr)
        sha = _git(root, "rev-parse", "HEAD")
        self.assertEqual(len(_commit_events(root, sha)), 1, done.stderr)
        status = _hook_status(root)
        self.assertEqual(status["status"], "ok", status)
        self.assertIn("run_id", status["hooks"]["post-commit"])

    def test_post_commit_hook_without_tools_records_broken_and_does_not_block(self):
        root = self.make_repo()
        self.install_hook(root, "post-commit")
        bootstrap_developer_project(root, name="Sample Project")
        empty = root.parent / "no-tools"
        empty.mkdir()
        done = self.git_commit(root, self.hook_env(empty), "src/unhooked.py")
        self.assertEqual(done.returncode, 0, done.stderr)
        status = _hook_status(root)
        self.assertEqual(status["status"], "broken")
        self.assertIn("Cosmos tools not found", status["reason"])

    def test_post_commit_hook_with_missing_graph_records_broken(self):
        root = self.make_repo()
        self.install_hook(root, "post-commit")
        bootstrap_developer_project(root, name="Sample Project")
        (root / ".cosmos" / "graph.json").unlink()
        done = self.git_commit(root, self.hook_env(REPO_ROOT), "src/nograph.py")
        self.assertEqual(done.returncode, 0, done.stderr)
        status = _hook_status(root)
        self.assertEqual(status["status"], "broken", status)
        self.assertIn("EX_NO_GRAPH", status["reason"])

    def test_post_checkout_hook_records_live_read_outcome(self):
        root = self.make_repo()
        self.install_hook(root, "post-checkout")
        bootstrap_developer_project(root, name="Sample Project")
        done = subprocess.run(
            ["git", "-C", str(root), "checkout", "-q", "-b", "feature"],
            capture_output=True, text=True, env=self.hook_env(REPO_ROOT),
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        status = _hook_status(root)
        entry = status["hooks"]["post-checkout"]
        self.assertEqual(entry["status"], "ok", status)
        self.assertIn("run_id", entry)


class ScopedSchemaValidationTests(unittest.TestCase):
    """P0.6: validate_graph(schema_scope=...) must skip only records outside the
    scope, and must never miss a real error inside it. Uses two minimal, otherwise
    schema-valid records so the only variable under test is scoping.
    """

    def _records(self):
        from tools.reference_repository_projection import stable_cosmos_ref

        valid_a = {
            "id": stable_cosmos_ref("scoped-validation-test:a"),
            "schema": "cosmos.node/1",
            "record_type": "node",
            "node_type": "entity",
            "entity_type": "core.project",
            "display_name": "A",
            "authority": {"class": "derived", "source": {"system": "git", "uri": "test"}},
            "provenance": [{"relation": "observed_from", "source": {"system": "git", "uri": "test"}, "observed_at": "2026-09-01T00:00:00Z"}],
            "temporal": {"created_at": "2026-09-01T00:00:00Z", "observed_at": "2026-09-01T00:00:00Z"},
        }
        valid_b = dict(valid_a, id=stable_cosmos_ref("scoped-validation-test:b"), display_name="B")
        invalid = dict(valid_a, id=stable_cosmos_ref("scoped-validation-test:c"), display_name="C")
        del invalid["record_type"]  # required field missing -> schema error
        return valid_a, valid_b, invalid

    def test_default_scope_validates_every_record(self):
        from tools.validate_ontology import validate_graph

        valid_a, valid_b, invalid = self._records()
        errors = validate_graph([valid_a, valid_b, invalid])
        self.assertTrue(any("record[2]" in e for e in errors), errors)

    def test_scope_excludes_records_outside_it(self):
        """An invalid record outside schema_scope is not schema-checked (by design:
        the caller is only allowed to exclude records it has already proven valid)."""
        from tools.validate_ontology import validate_graph

        valid_a, valid_b, invalid = self._records()
        errors = validate_graph([valid_a, valid_b, invalid], schema_scope=[0, 1])
        self.assertEqual(errors, [])

    def test_scope_still_catches_a_real_error_inside_it(self):
        from tools.validate_ontology import validate_graph

        valid_a, valid_b, invalid = self._records()
        errors = validate_graph([valid_a, valid_b, invalid], schema_scope=[2])
        self.assertTrue(any("record[2]" in e for e in errors), errors)

    def test_scope_never_weakens_cross_record_checks(self):
        """Duplicate ids / unresolved refs must still be caught across the WHOLE
        graph even when schema_scope excludes the offending records."""
        from tools.validate_ontology import validate_graph

        valid_a, valid_b, _ = self._records()
        dup = dict(valid_b, id=valid_a["id"])  # duplicate of valid_a's id
        errors = validate_graph([valid_a, dup], schema_scope=[])
        self.assertTrue(any("duplicate" in e.lower() for e in errors), errors)


class IncrementalArtifactReuseTests(TempRepoMixin, unittest.TestCase):
    """P0.6: an unchanged file's artifact record is reused verbatim, not rebuilt,
    and this never produces duplicate or stale-but-wrong records.
    """

    def test_unchanged_files_are_reused_not_rebuilt(self):
        root = self.make_repo()
        bootstrap_developer_project(root, name="Sample Project")
        first = refresh_project_world(root)
        first_graph = {r["id"]: r for r in _load_graph(root)}

        unchanged = refresh_project_world(root)
        self.assertFalse(unchanged["refreshed"])

        # Byte-exact write: Path.write_text translates "\n" to the platform line
        # separator on Windows, and _content_hash hashes raw bytes — asserting an
        # LF-only sha256 against a CRLF file can never pass there (pre-existing
        # Windows-only baseline failure since 2026-09-24, ratchet-accepted).
        # Writing exactly the bytes under assertion keeps the invariant true on
        # every platform: the record's content_hash IS sha256 of this file's bytes.
        (root / "src" / "app.py").write_bytes(b"READY = False\n")
        second = refresh_project_world(root)
        self.assertTrue(second["refreshed"])

        # Exactly the one changed file was rebuilt; every other project file
        # (README.md, docs/STATUS.md) was reused verbatim.
        self.assertEqual(second["artifact_cache"]["rebuilt"], 1, second["artifact_cache"])
        self.assertEqual(second["artifact_cache"]["reused"], second["project_file_count"] - 1, second["artifact_cache"])

        graph = _load_graph(root)
        ids = [r["id"] for r in graph]
        self.assertEqual(len(ids), len(set(ids)), "reuse produced duplicate ids")

        by_id = {r["id"]: r for r in graph}
        readme_id = next(
            r["id"] for r in graph
            if (r.get("extensions") or {}).get(MANAGED_EXTENSION, {}).get("source_path") == "README.md"
        )
        # Verbatim reuse: the unchanged file's record is byte-identical to the one
        # generated on the *first* refresh (same revision/observed_at/content_hash),
        # proving it was never rebuilt for this commit.
        self.assertEqual(by_id[readme_id], first_graph[readme_id])

        app_id = next(
            r["id"] for r in graph
            if (r.get("extensions") or {}).get(MANAGED_EXTENSION, {}).get("source_path") == "src/app.py"
        )
        self.assertNotEqual(by_id[app_id], first_graph[app_id], "changed file's record must be rebuilt")
        self.assertEqual(by_id[app_id]["content_hash"]["value"], hashlib.sha256(b"READY = False\n").hexdigest())

    def test_added_and_deleted_files_are_handled_correctly(self):
        root = self.make_repo()
        bootstrap_developer_project(root, name="Sample Project")
        refresh_project_world(root)

        (root / "src" / "extra.py").write_text("X = 1\n", encoding="utf-8")
        (root / "src" / "app.py").unlink()
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "add extra, remove app")
        result = refresh_project_world(root)
        self.assertTrue(result["refreshed"])

        managed_paths = {
            (r.get("extensions") or {}).get(MANAGED_EXTENSION, {}).get("source_path")
            for r in _load_graph(root) if _managed_kind(r) == "artifact"
        }
        self.assertIn("src/extra.py", managed_paths)
        self.assertNotIn("src/app.py", managed_paths)
        ids = [r["id"] for r in _load_graph(root)]
        self.assertEqual(len(ids), len(set(ids)))


class WorldFreshnessOnCommitTests(TempRepoMixin, unittest.TestCase):
    """P0.6: the actual behavior fix — capture_commit must keep CURRENT.md fresh
    on every commit, not just at first attach, without any separate manual
    refresh call (the "stale bind_context" the plan item names)."""

    def setUp(self):
        from tools import cosmos_capture_hook

        self.hook = cosmos_capture_hook

    def test_capture_commit_refreshes_current_md_without_a_manual_refresh(self):
        root = self.make_repo()
        bootstrap_developer_project(root, name="Sample Project")
        refresh_project_world(root)
        before = (root / ".cosmos" / "CURRENT.md").read_text(encoding="utf-8")
        self.assertIn("Ship the first slice.", before)

        (root / "docs" / "STATUS.md").write_text(
            "# Status\n\n**Next:** Ship the second slice.\n", encoding="utf-8"
        )
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "advance status")

        code, message = self.hook.capture_commit(str(root))
        self.assertEqual(code, self.hook.EX_OK, message)
        self.assertIn("world refreshed", message)

        # No manual refresh_project_world() call here: capture_commit's own
        # post-write refresh must be what updated CURRENT.md.
        after = (root / ".cosmos" / "CURRENT.md").read_text(encoding="utf-8")
        self.assertIn("Ship the second slice.", after)
        self.assertNotIn("Ship the first slice.", after)

    def test_refresh_failure_after_capture_is_reported_not_masked(self):
        root = self.make_repo()
        bootstrap_developer_project(root, name="Sample Project")
        refresh_project_world(root)
        (root / "docs" / "STATUS.md").write_text(
            "# Status\n\n**Next:** Ship the second slice.\n", encoding="utf-8"
        )
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "advance status")

        import tools.cosmos_developer_world as cdw

        def boom(*args, **kwargs):
            raise RuntimeError("simulated world refresh failure")

        original = cdw.refresh_project_world
        cdw.refresh_project_world = boom
        try:
            code, message = self.hook.capture_commit(str(root))
        finally:
            cdw.refresh_project_world = original

        # The capture itself must still be honestly reported as having happened...
        self.assertIn("captured", message)
        sha = _git(root, "rev-parse", "HEAD")
        self.assertEqual(len(_commit_events(root, sha)), 1, "capture must still have written the event")
        # ...but the exit code must not claim full success (never fabricate "ok").
        self.assertNotEqual(code, self.hook.EX_OK)
        self.assertIn("world refresh did not complete", message)


class RealisticScaleTimingTests(unittest.TestCase):
    """P0.6: real timing evidence on a realistic-size project (hundreds of files),
    with an instrumented, non-flaky assertion (files actually rebuilt) alongside
    a wall-clock assertion that carries real headroom.
    """

    N_FILES = 300

    def _make_project(self, tmp_path: Path) -> Path:
        root = tmp_path / "sample"
        root.mkdir()
        _git(root, "init", "-q")
        _git(root, "config", "user.name", "Cosmos Test")
        _git(root, "config", "user.email", "cosmos@example.invalid")
        (root / "README.md").write_text("# Synth\n\n**Next:** Ship the synthetic milestone.\n", encoding="utf-8")
        (root / "docs").mkdir()
        (root / "docs" / "STATUS.md").write_text("# Status\n\n**Current task:** Do the thing.\n", encoding="utf-8")
        (root / "src").mkdir()
        per_dir = 20
        index = 0
        pkg = 0
        while index < self.N_FILES:
            pkg_dir = root / "src" / f"pkg{pkg}"
            pkg_dir.mkdir()
            for _ in range(per_dir):
                if index >= self.N_FILES:
                    break
                content = f"# module {index}\n" + "\n".join(f"x{j} = {j}" for j in range(30)) + "\n"
                (pkg_dir / f"mod{index}.py").write_text(content, encoding="utf-8")
                index += 1
            pkg += 1
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", "initial synthetic project")
        return root

    def test_post_commit_refresh_is_incremental_not_a_full_rewalk(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-p0-6-scale-")
        self.addCleanup(temp.cleanup)
        root = self._make_project(Path(temp.name))
        bootstrap_developer_project(root, name="Synthetic Project")

        t0 = time.perf_counter()
        first = refresh_project_world(root, force=True)
        full_build_seconds = time.perf_counter() - t0
        self.assertEqual(first["project_file_count"], self.N_FILES + 2)  # + README + STATUS

        (root / "src" / "pkg0" / "mod0.py").write_text("# module 0 changed\nx0 = 999\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "change one file")

        t0 = time.perf_counter()
        second = refresh_project_world(root, force=True)
        incremental_seconds = time.perf_counter() - t0

        self.assertTrue(second["refreshed"])
        # Instrumented, non-flaky proof of incrementality: only the one changed
        # file was actually rebuilt, regardless of total project size.
        self.assertEqual(second["artifact_cache"]["rebuilt"], 1, second["artifact_cache"])
        self.assertEqual(second["artifact_cache"]["reused"], self.N_FILES + 1, second["artifact_cache"])

        # Wall-clock, with real headroom: the incremental refresh must be well
        # under both the old ~80s figure the plan cites and this run's own
        # from-scratch cost, not just an absolute number tiny enough to pass on
        # any repo size.
        self.assertLess(incremental_seconds, 10.0, "P0.6 requirement: under 10s")
        self.assertLess(
            incremental_seconds, full_build_seconds / 3,
            f"incremental ({incremental_seconds:.3f}s) should be a small fraction of "
            f"a full rebuild ({full_build_seconds:.3f}s) on {self.N_FILES} files",
        )


if __name__ == "__main__":
    unittest.main()
