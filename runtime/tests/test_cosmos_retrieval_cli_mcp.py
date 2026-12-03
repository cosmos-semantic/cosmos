"""Retrieval product paths: ``cosmos retrieval`` CLI and the ``cosmos_search`` MCP tool (W1b).

The CLI is run exactly as an operator runs it (``python -m tools.cosmos
retrieval ...`` in a subprocess) and the MCP server is started as a script
from a foreign working directory. Every corpus is a temporary git repository.
"""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:  # unittest discover -s runtime/tests
    import _retrieval_fixtures as fx
    from _world_isolation import isolate_world
except ImportError:  # dotted import
    from runtime.tests import _retrieval_fixtures as fx
    from runtime.tests._world_isolation import isolate_world

from tools import cosmos_mcp_server as mcp
from tools.cosmos_retrieval import build_index

REPO_ROOT = Path(__file__).resolve().parents[2]
_STRIP_ENV = ("COSMOS_RETRIEVAL_MODEL_DIR", "COSMOS_RETRIEVAL_ROOT", "COSMOS_RETRIEVAL_DISABLE_SQLITE_VEC", "PYTHONPATH")


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


class RetrievalCliProductPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-retrieval-cli-")
        self.addCleanup(self._tmp.cleanup)
        self.root = fx.make_repo(self._tmp.name)

    def _cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "tools.cosmos", "retrieval", *args],
            cwd=str(REPO_ROOT),
            env=_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=300,
        )

    def test_status_build_search_lifecycle(self) -> None:
        missing = self._cli("status", "--root", str(self.root))
        self.assertEqual(missing.returncode, 2, missing.stderr)
        self.assertIn("MISSING", missing.stdout)

        no_index = self._cli("search", "anything", "--root", str(self.root))
        self.assertEqual(no_index.returncode, 2)
        self.assertIn("retrieval build", no_index.stderr)

        built = self._cli("build", "--root", str(self.root), "--json")
        self.assertEqual(built.returncode, 0, built.stderr)
        build_report = json.loads(built.stdout)
        self.assertEqual(build_report["indexed_files"], len(fx.GOLDEN_CORPUS))
        self.assertEqual(build_report["embedder"]["name"], "bm25-lexical")

        st = self._cli("status", "--root", str(self.root), "--json")
        self.assertEqual(st.returncode, 0, st.stderr)
        report = json.loads(st.stdout)
        for key in ("indexed_files", "index_commit", "head", "stale", "retrieval_backend", "vector_backend"):
            self.assertIn(key, report)
        self.assertFalse(report["stale"])

        human = self._cli("status", "--root", str(self.root))
        self.assertEqual(human.returncode, 0, human.stderr)
        for label in ("indexed files:", "index commit:", "HEAD:", "stale:         no", "backend:       bm25-lexical"):
            self.assertIn(label, human.stdout)

        for query, expected in fx.GOLDEN_QUERIES:
            found = self._cli("search", query, "--root", str(self.root), "--json", "--limit", "3")
            self.assertEqual(found.returncode, 0, found.stderr)
            self.assertEqual(json.loads(found.stdout)["results"][0]["path"], expected, query)

        (self.root / "docs" / "obligations.md").write_text("# changed\n", encoding="utf-8")
        stale = self._cli("status", "--root", str(self.root))
        self.assertEqual(stale.returncode, 1)
        self.assertIn("stale:         yes", stale.stdout)

    def test_not_a_repository_is_exit_2(self) -> None:
        plain = Path(self._tmp.name) / "plain"
        plain.mkdir()
        proc = self._cli("status", "--root", str(plain))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not inside a git work tree", proc.stderr)


class CosmosSearchMcpToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-retrieval-mcp-")
        self.addCleanup(self._tmp.cleanup)
        isolate_world(self, Path(self._tmp.name) / "world")
        self.root = fx.make_repo(self._tmp.name)
        env = mock.patch.dict(os.environ, _env(COSMOS_RETRIEVAL_ROOT=str(self.root)), clear=True)
        env.start()
        self.addCleanup(env.stop)

    def _call(self, arguments: dict) -> tuple[dict, bool]:
        response = mcp.handle_request(
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "cosmos_search", "arguments": arguments}}
        )
        result = response["result"]
        return json.loads(result["content"][0]["text"]), result["isError"]

    def test_tool_is_listed_with_required_query(self) -> None:
        response = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools = {tool["name"]: tool for tool in response["result"]["tools"]}
        self.assertIn("cosmos_search", tools)
        self.assertEqual(tools["cosmos_search"]["inputSchema"]["required"], ["query"])

    def test_missing_index_is_an_explicit_error_and_builds_nothing(self) -> None:
        payload, is_error = self._call({"query": "session start hook"})
        self.assertTrue(is_error)
        self.assertIn("retrieval build", payload["error"])
        self.assertFalse((self.root / ".cosmos").exists())

    def test_invalid_arguments_are_rejected(self) -> None:
        for arguments in ({}, {"query": "  "}, {"query": "x", "limit": 0}, {"query": "x", "limit": "5"},
                          {"query": "x", "max_per_file": -1}, {"query": "x", "limit": True}):
            payload, is_error = self._call(arguments)
            self.assertTrue(is_error, arguments)

    def test_ranked_chunks_with_backend_and_freshness(self) -> None:
        build_index(self.root)
        head = fx.git(self.root, "rev-parse", "HEAD").stdout.strip()
        payload, is_error = self._call({"query": "obligation ledger hash chain", "limit": 3})
        self.assertFalse(is_error, payload)
        top = payload["results"][0]
        self.assertEqual(top["path"], "docs/obligations.md")
        for key in ("start_line", "end_line", "score", "backend", "snippet"):
            self.assertIn(key, top)
        self.assertLessEqual(top["start_line"], top["end_line"])
        self.assertEqual(top["backend"], "bm25-lexical")
        self.assertEqual(payload["backend"]["retrieval_backend"], "bm25-lexical")
        self.assertEqual(payload["freshness"]["index_commit"], head)
        self.assertEqual(payload["freshness"]["head"], head)
        self.assertFalse(payload["freshness"]["stale"])

        fx.write_files(self.root, {"docs/extra.md": "# extra\n"})
        fx.commit_all(self.root, "move HEAD")
        payload, is_error = self._call({"query": "obligation ledger"})
        self.assertFalse(is_error)
        self.assertTrue(payload["freshness"]["stale"])
        self.assertNotEqual(payload["freshness"]["index_commit"], payload["freshness"]["head"])
        self.assertTrue(any("STALE" in note for note in payload["notes"]))


class McpServerProductPathTests(unittest.TestCase):
    def test_server_script_answers_cosmos_search_from_project_cwd(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cosmos-retrieval-mcp-proc-") as tmp:
            root = fx.make_repo(tmp)
            # The server only answers inside a Cosmos world, so attach the fixture project the
            # way `cosmos init` does (the manifest names the world).
            (root / "cosmos.environment.json").write_text(
                json.dumps({"environment_id": "cosmos:environment:developer:retrieval-fixture"}), encoding="utf-8")
            env_patch = mock.patch.dict(os.environ, _env(), clear=True)
            with env_patch:
                build_index(root)
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "cosmos_search", "arguments": {"query": "session start hook", "limit": 2}}},
            ]
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "tools" / "cosmos_mcp_server.py")],
                cwd=str(root / "hooks"),
                env=_env(),
                input="".join(json.dumps(r) + "\n" for r in requests),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            call = next(r for r in responses if r.get("id") == 2)
            self.assertFalse(call["result"]["isError"], call)
            payload = json.loads(call["result"]["content"][0]["text"])
            self.assertEqual(Path(payload["root"]), root.resolve())
            self.assertEqual(payload["results"][0]["path"], "hooks/session_start.py")
            self.assertIn("stale", payload["freshness"])


if __name__ == "__main__":
    unittest.main()
