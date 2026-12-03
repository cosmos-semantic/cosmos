from __future__ import annotations

import json
import sqlite3
from tools import cosmos_proc as subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from tools.cosmos15_operator import bootstrap_developer_project
from tools.reference_observatory import (
    _resolve_project_manifest,
    build_world_payload,
    make_handler,
    read_defensibility_metrics,
    read_runtime_activation,
)


class Cosmos15ObservatoryTests(unittest.TestCase):
    def test_all_worlds_are_mapped_without_mutating_source_graphs(self):
        payload = build_world_payload("all")
        worlds = {node["world"] for node in payload["nodes"]}
        self.assertEqual(
            worlds,
            {"self_hosting", "personal", "developer", "company"},
        )
        self.assertGreater(payload["counts"]["nodes"], 0)
        self.assertGreater(payload["counts"]["edges"], 0)
        self.assertEqual(payload["observatory_mode"], "read_only")
        self.assertTrue(all("|" in node["id"] for node in payload["nodes"]))

    def test_each_reference_world_can_be_viewed_independently(self):
        for world in ("self_hosting", "personal", "developer", "company"):
            with self.subTest(world=world):
                payload = build_world_payload(world)
                self.assertTrue(payload["nodes"])
                self.assertTrue(all(node["world"] == world for node in payload["nodes"]))
                self.assertTrue(all(edge["world"] == world for edge in payload["edges"]))

    def test_attached_project_replaces_reference_developer_fixture(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-observatory-project-") as temp:
            root = Path(temp) / "attached"
            root.mkdir()
            subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=600)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True, timeout=600)
            subprocess.run(["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"], check=True, timeout=600)
            (root / "README.md").write_text("# Attached Project\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=600)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True, timeout=600)
            bootstrap_developer_project(root, name="Attached Project")

            manifest = root / "cosmos.environment.json"
            payload = build_world_payload("developer", project_manifest=manifest)

            self.assertEqual(payload["counts"], {"nodes": 4, "edges": 2})
            self.assertEqual(
                next(item["label"] for item in payload["worlds"] if item["id"] == "developer"),
                "Attached Project",
            )
            labels = {node["label"] for node in payload["nodes"]}
            self.assertIn("Attached Project", labels)
            self.assertNotIn("Atlas Commerce", labels)
            self.assertTrue(payload["metadata"]["developer"]["attached_project"])

    def test_runtime_db_auto_discovers_attached_project_manifest(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-observatory-infer-") as temp:
            root = Path(temp)
            manifest = root / "cosmos.environment.json"
            manifest.write_text("{}\n", encoding="utf-8")
            db_dir = root / ".cosmos"
            db_dir.mkdir()
            db = db_dir / "runtime.sqlite3"
            db.write_bytes(b"")

            self.assertEqual(_resolve_project_manifest(db, None), manifest.resolve())

    def test_runtime_overlay_reads_latest_binding_and_events(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-observatory-db-") as temp:
            db = Path(temp) / "runtime.sqlite3"
            conn = sqlite3.connect(db)
            conn.executescript(
                """
                CREATE TABLE runtime_tasks (task_ref TEXT PRIMARY KEY, objective TEXT);
                CREATE TABLE runtime_episodes (
                    episode_id TEXT PRIMARY KEY,
                    state TEXT,
                    task_ref TEXT
                );
                CREATE TABLE runtime_bindings (
                    binding_id TEXT PRIMARY KEY,
                    episode_id TEXT,
                    task_ref TEXT,
                    graph_revision TEXT,
                    bundle_json TEXT,
                    created_at TEXT
                );
                CREATE TABLE runtime_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    episode_id TEXT,
                    event_type TEXT,
                    occurred_at TEXT,
                    payload_json TEXT
                );
                """
            )
            conn.execute(
                "INSERT INTO runtime_tasks VALUES (?, ?)",
                ("task:1", "Inspect project state"),
            )
            conn.execute(
                "INSERT INTO runtime_episodes VALUES (?, ?, ?)",
                ("episode:1", "executing", "task:1"),
            )
            conn.execute(
                "INSERT INTO runtime_bindings VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "binding:1",
                    "episode:1",
                    "task:1",
                    "rev:1",
                    json.dumps({
                        "items": [
                            {"source_ref": "cosmos:test:1", "role": "governing"},
                            {"source_ref": "cosmos:test:2", "role": "supporting"},
                        ]
                    }),
                    "2026-09-01T18:00:00Z",
                ),
            )
            conn.execute(
                "INSERT INTO runtime_events (episode_id,event_type,occurred_at,payload_json) VALUES (?,?,?,?)",
                (
                    "episode:1",
                    "runtime.authorization.decision",
                    "2026-09-01T18:00:01Z",
                    json.dumps({
                        "attempted_effect": {
                            "action": "repository.read",
                            "resource_ref": "repo:test",
                        },
                        "decision": {"result": "allow"},
                    }),
                ),
            )
            conn.commit()
            conn.close()

            overlay = read_runtime_activation(db)
            self.assertTrue(overlay["connected"])
            self.assertEqual(overlay["binding_id"], "binding:1")
            self.assertEqual(
                overlay["selected_refs"],
                ["cosmos:test:1", "cosmos:test:2"],
            )
            self.assertEqual(overlay["roles"]["cosmos:test:1"], "governing")
            self.assertEqual(overlay["events"][0]["decision"], "allow")
            self.assertIn("no model-private reasoning", overlay["note"])

    def test_http_surface_rejects_mutation_methods(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(runtime_db=None),
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"

            def _get(url):
                # F1 pattern (receipt chk-7cea03ed, shard1/batch6): a >5s
                # getresponse under full-suite shard load is transport
                # starvation, not an HTTP answer — one bounded retry; every
                # contract assertion below stays exactly as strict.
                try:
                    return urllib.request.urlopen(url, timeout=5)
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    time.sleep(0.25)
                    return urllib.request.urlopen(url, timeout=5)

            with _get(base + "/api/status") as response:
                status = json.loads(response.read())
            self.assertEqual(status["mode"], "read_only")

            request = urllib.request.Request(
                base + "/api/status",
                data=b"{}",
                method="POST",
            )
            # One bounded transport retry, then the SAME contract: the server
            # must ANSWER 405 (a server that accepts the mutation still fails
            # here — no exception at all; a non-405 answer still fails below).
            answered = None
            for attempt in range(2):
                try:
                    urllib.request.urlopen(request, timeout=5)
                except urllib.error.HTTPError as exc:
                    answered = exc
                    break
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                    if attempt:
                        raise
                    time.sleep(0.25)
            if answered is None:
                self.fail("no HTTP answer for a mutation request — the read-only contract was not exercised")
            self.assertEqual(answered.code, 405)
            self.assertEqual(answered.headers.get("Allow"), "GET, HEAD")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_visual_assets_explicitly_distinguish_trace_from_private_reasoning(self):
        root = Path(__file__).resolve().parents[2]
        html = (root / "tools/observatory/index.html").read_text(encoding="utf-8")
        js = (root / "tools/observatory/app.js").read_text(encoding="utf-8")
        self.assertIn("Execution trace", html)
        self.assertIn("Private model reasoning is not exposed", html)
        self.assertIn("/api/activation", js)


class DefensibilityMetricsTests(unittest.TestCase):
    """read_defensibility_metrics must report genuinely computed values, never
    a fabricated constant dressed up as a live measurement (W1a.05 fabrication
    audit on tools/cosmos_defensibility_qualification.py's Track 5)."""

    def test_empty_world_reports_honest_zero_counts(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-defensibility-metrics-") as tmp:
            metrics = read_defensibility_metrics(Path(tmp))
        self.assertEqual(metrics["status"], "ok")
        self.assertEqual(metrics["epistemic_moat"]["ground_truth_nodes"], 0)
        self.assertIsNone(metrics["epistemic_moat"]["live_reachability_rate"])
        self.assertEqual(metrics["boundary_enforcement"]["effects_logged"], 0)
        self.assertEqual(metrics["boundary_enforcement"]["denied_or_blocked_effects"], 0)

    def test_reachability_rate_reflects_actual_lifecycle_states(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-defensibility-metrics-") as tmp:
            root = Path(tmp)
            cosmos_dir = root / ".cosmos"
            cosmos_dir.mkdir()
            graph = [
                {"record_type": "node", "id": "n1", "lifecycle_state": "live"},
                {"record_type": "node", "id": "n2", "lifecycle_state": "stale"},
                {"record_type": "edge", "source": "n1", "target": "n2"},
            ]
            (cosmos_dir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")
            metrics = read_defensibility_metrics(root)
        self.assertEqual(metrics["epistemic_moat"]["ground_truth_nodes"], 2)
        self.assertEqual(metrics["epistemic_moat"]["live_nodes"], 1)
        self.assertEqual(metrics["epistemic_moat"]["live_reachability_rate"], 0.5)

    def test_denied_effects_are_actually_counted_from_the_log(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-defensibility-metrics-") as tmp:
            root = Path(tmp)
            studio = root / ".cosmos" / "studio"
            studio.mkdir(parents=True)
            log_lines = [
                json.dumps({"verdict": "permitted"}),
                json.dumps({"verdict": "denied"}),
                json.dumps({"verdict": "blocked"}),
            ]
            (studio / "effect-log.jsonl").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
            metrics = read_defensibility_metrics(root)
        self.assertEqual(metrics["boundary_enforcement"]["effects_logged"], 3)
        self.assertEqual(metrics["boundary_enforcement"]["denied_or_blocked_effects"], 2)

    def test_no_fabricated_roi_or_hardcoded_status_fields(self):
        # Regression guard: the original snapshot version of this function
        # returned a dead-branch "always 1.0" reachability rate, a hardcoded
        # "drift_prevention": "VERIFIED", a fabricated 0.94 hallucination
        # avoidance rate, and invented ROI percentages. None of that may
        # reappear.
        with tempfile.TemporaryDirectory(prefix="cosmos-defensibility-metrics-") as tmp:
            metrics = read_defensibility_metrics(Path(tmp))
        self.assertNotIn("roi_multipliers", metrics)
        self.assertNotIn("hallucination_mitigation", metrics)
        self.assertNotIn("drift_prevention", metrics["epistemic_moat"])


if __name__ == "__main__":
    unittest.main()
