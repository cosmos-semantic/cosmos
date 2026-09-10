from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
import threading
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
            subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"], check=True)
            (root / "README.md").write_text("# Attached Project\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True)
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
            with urllib.request.urlopen(base + "/api/status", timeout=5) as response:
                status = json.loads(response.read())
            self.assertEqual(status["mode"], "read_only")

            request = urllib.request.Request(
                base + "/api/status",
                data=b"{}",
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(ctx.exception.code, 405)
            self.assertEqual(ctx.exception.headers.get("Allow"), "GET, HEAD")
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


if __name__ == "__main__":
    unittest.main()
