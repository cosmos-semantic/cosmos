"""End-to-end substrate-liveness guard: init -> attach every gateway -> bind.

This is the "all gateways are alive and agents can see the world" chain, proven
in CI on every commit rather than only by hand on a machine that happens to have
the tools installed. It complements the per-adapter render-probe and ring tests
(test_cosmos_project_adapters.py) by exercising the whole path a real onboarding
takes: build the World, write every adapter's doorway file into a genuinely
attached project, and confirm an agent then binds to that World (bound, not
UNBOUND).

Uses a throwaway Git repository; nothing reads the host's real .cosmos.
"""
from __future__ import annotations

from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools.cosmos15_operator import bootstrap_developer_project
from tools.cosmos_binding import binding
from tools.cosmos_project_adapters import ADAPTERS, attach_all


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


class SubstrateLivenessTests(unittest.TestCase):
    def make_project(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-substrate-liveness-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        (root / "src").mkdir(parents=True)
        _git(root, "init", "-q")
        _git(root, "config", "user.name", "Cosmos Test")
        _git(root, "config", "user.email", "cosmos@example.invalid")
        _git(root, "config", "core.autocrlf", "false")
        (root / "README.md").write_text("# Sample\n", encoding="utf-8")
        (root / "src" / "app.py").write_text("READY = True\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", "initial")
        return root

    def test_init_attach_all_gateways_then_bind(self):
        root = self.make_project()

        # 1) Build the World (the core of `cosmos init`).
        boot = bootstrap_developer_project(root)
        env_id = boot["environment_id"]
        self.assertTrue((root / "cosmos.environment.json").is_file())
        self.assertTrue((root / ".cosmos" / "graph.json").is_file())

        # 2) Attach every registered gateway; each must connect and write a
        #    doorway file carrying this World's id (so the tool that reads it
        #    sees THIS World, not a stale or empty one).
        results = attach_all(root)
        self.assertEqual(
            {r["adapter"] for r in results},
            set(ADAPTERS),
            "attach_all must cover every registered adapter",
        )
        for r in results:
            self.assertTrue(r["connected"], f"{r['adapter']} did not connect")
            target = Path(r["target_file"])
            self.assertTrue(target.is_file(), f"{r['adapter']} wrote no doorway file")
            body = target.read_text(encoding="utf-8", errors="ignore")
            self.assertIn(env_id, body, f"{r['adapter']} doorway lacks the World id")

        # 3) An agent in the attached project now binds to the World.
        b = binding(root)
        self.assertTrue(b["bound"], "agent should see the World after attach, not UNBOUND")
        self.assertEqual(b["environment"], env_id)
        self.assertFalse(b.get("world_stale", False), "freshly built World must not be stale")

    def test_each_gateway_block_is_written_exactly_once_no_stomping(self):
        """Adapters may share a doorway file (cursor/cursor-rules,
        windsurf/windsurf-rules) but must not stomp each other: each adapter's
        own namespaced managed block appears exactly once in its target, with a
        balanced start/end marker pair. This is the property the namespaced
        markers exist to guarantee.
        """
        root = self.make_project()
        bootstrap_developer_project(root)
        attach_all(root)
        checked = 0
        for name, adapter in ADAPTERS.items():
            target = root / adapter.target
            self.assertTrue(target.is_file(), f"{name} wrote no doorway file")
            # JSON-style adapters carry the World in a JSON structure, not the
            # HTML-comment managed markers; the marker property only applies to
            # markdown/text doorways.
            if adapter.style not in ("markdown", "text"):
                continue
            body = target.read_text(encoding="utf-8", errors="ignore")
            self.assertEqual(
                body.count(adapter.start_marker), 1,
                f"{name}: expected exactly one start marker in {adapter.target}",
            )
            self.assertEqual(
                body.count(adapter.end_marker), 1,
                f"{name}: expected exactly one end marker in {adapter.target}",
            )
            checked += 1
        self.assertGreaterEqual(checked, 50, "sanity: most adapters are marker-style")


if __name__ == "__main__":
    unittest.main()
