"""LC1.21 — MCP and gateway live proof (worker C4b, DEC-2026-0927-01).

Nothing here is a mock, a stubbed response, or a rendered file:

1. **Wire handshake.** A real subprocess ``tools/cosmos_mcp_server.py`` speaks
   newline-delimited JSON-RPC 2.0 over stdio — ``initialize`` →
   ``notifications/initialized`` → ``tools/list`` → ``tools/call`` → ``ping``
   → unknown-method — and the test asserts the Cosmos World binding
   (world / HEAD / plan / wave / work-unit / freshness) comes back **on the
   wire**, both as the structured ``cosmos`` block and as the shared
   SessionStart binding text.
2. **Governed tools.** Every tool the server exposes is driven over that wire
   with representative arguments and must produce its real governed decision
   (effect-gateway allow/deny, boundary denial, lease verdict, shim fail-closed
   denial, operator-authority refusal, honest input validation). A tool that
   cannot run in this environment must say so honestly — never fabricate
   success. The resulting governance table is written to
   ``COSMOS_MCP_TABLE_OUT`` when that variable is set.
3. **Real effect gateway.** ``cosmos_propose_effect`` decisions come from the
   runtime ``AuthorizationGateway`` (reference-authorization capability
   envelope + LC0.4 plan-before-code + LC0.5 scope-freeze + LC0.6
   one-active-wave), tokens are verifiable against their *stored* decision,
   and a hand-written token never validates.
4. **Registration round-trip.** Each harness's config is written, parsed back
   with that harness's own parser, asserted shape-correct, byte-idempotent on
   re-registration, and non-destructive to pre-existing user configuration.

Environment bounds (documented, not hidden): this sandbox blocks egress and
two binding facts shell out to the network (forge protection via ``gh``,
branch audit via ``git fetch``). Spawned servers get a PATH without GitHub
CLI and ``GIT_ALLOW_PROTOCOL=file`` so those facts degrade exactly as the
product documents instead of hanging the suite.

Fix-forward (coordinator regression chk-5d8c3ec8387c3c984b14 /
chk-1d433ed21c46e235729b, 2026-09-28): the World this module's handshake
binds to is built **in a temp root** — a throwaway git checkout of the exact
documents the binding derives facts from, bootstrapped by the product's own
``bootstrap_developer_project`` — and every spawned server runs with its cwd
there. The repository's ``.cosmos/`` is never created, never rewritten, and
is fingerprinted (rglob + size + ``st_mtime_ns``, mirroring
``runtime/tests/test_retrieval_live_c5.py``) around this module so ANY write
fails the run. Repository facts used by assertions (git HEAD, obligation
ledger, plan registry) are read-only.

Hard rules honored by this module: ephemeral/loopback-free stdio only,
bounded per-request timeouts, ``governance/obligations/ledger.jsonl`` and the
scope-freeze denial journal must be byte-identical across the whole run
(module-level sentinel + snapshot guards), no certify()/auto_certify path is
touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER = REPO_ROOT / "tools" / "cosmos_mcp_server.py"
REPO_COSMOS = REPO_ROOT / ".cosmos"

# Byte-identical across the whole run: these files are governed state this
# test must never mutate (hard rule of the LC1.21 work-unit).
GOVERNANCE_SENTINELS = (
    "governance/obligations/ledger.jsonl",
    "governance/policy/scope-freeze-denials.jsonl",
    "governance/policy/scope-freeze.json",
    "governance/obligations/sources.json",
)


def _sentinel_hashes() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for rel in GOVERNANCE_SENTINELS:
        path = REPO_ROOT / rel
        out[rel] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return out


def _tracked_status() -> set[str]:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "status", "--porcelain=v1", "--untracked-files=all"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    return set(proc.stdout.splitlines())


def _git(*args: str) -> str:
    # Repository-root git helper (read-only facts used by assertions).
    return _git_at(REPO_ROOT, *args)


def wire_env(**overrides: str) -> dict[str, str]:
    """Environment for a spawned MCP server: no inherited PYTHONPATH/graph,
    no GitHub CLI on PATH, no https transport for git, and every mutable
    store redirected into the caller's temp dirs."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH",
                        "COSMOS_MCP_GATEWAY_DB", "COSMOS_EVIDENCE_ROOT",
                        "COSMOS_STUDIO_EFFECT_LOG", "COSMOS_MCP_BINDING_BUDGET",
                        "COSMOS_MCP_GOVERNANCE")}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep) if "github cli" not in p.lower()
    )
    env["GIT_ALLOW_PROTOCOL"] = "file"
    env.update(overrides)
    return env


class StdioMcpClient:
    """Newline-JSON-RPC 2.0 client over the server's real stdio transport.

    Every response line is captured as a transcript entry; requests are
    matched by JSON-RPC id with a hard timeout, and the server process is
    always reaped.
    """

    def __init__(self, env: dict[str, str], *, name: str = "wire", cwd: Path = REPO_ROOT):
        self.name = name
        self.transcript: list[str] = []
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1, env=env, cwd=str(cwd),
        )
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._next_id = 0
        self.stderr_tail = ""

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._queue.put(line.rstrip("\n"))
        self._queue.put(None)

    def _write(self, payload: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        line = json.dumps(payload)
        self.transcript.append(f"→ {line}")
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None,
                *, timeout: float = 120.0) -> dict[str, Any]:
        self._next_id += 1
        rid = self._next_id
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f"[{self.name}] no response to {method!r} within {timeout}s; "
                    f"transcript tail: {self.transcript[-3:]}"
                )
            try:
                line = self._queue.get(timeout=min(remaining, 5.0))
            except queue.Empty:
                continue
            if line is None:
                raise AssertionError(f"[{self.name}] server stdout closed while waiting for {method!r}")
            self.transcript.append(f"← {line}")
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if message.get("id") == rid:
                return message

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def call_tool(self, name: str, arguments: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        response = self.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)
        self.assert_no_rpc_error(response)
        result = response.get("result") or {}
        content = result.get("content") or []
        if not content or content[0].get("type") != "text":
            raise AssertionError(f"[{self.name}] {name}: response has no text content: {result}")
        payload = json.loads(content[0]["text"])
        if not isinstance(payload, dict):
            raise AssertionError(f"[{self.name}] {name}: payload is not a JSON object: {payload!r}")
        payload["__isError"] = bool(result.get("isError"))
        return payload

    @staticmethod
    def assert_no_rpc_error(response: dict[str, Any]) -> None:
        if "error" in response:
            raise AssertionError(f"JSON-RPC error: {response['error']}")

    def close(self) -> None:
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except Exception:  # noqa: BLE001 - always reap below
            self.proc.kill()
            self.proc.wait(timeout=30)
        try:
            if self.proc.stderr:
                self.stderr_tail = self.proc.stderr.read()[-4000:]
        except Exception:  # noqa: BLE001
            self.stderr_tail = ""
        self._reader.join(timeout=5)


# ---------------------------------------------------------------------------------
# Repository .cosmos fingerprint guard (mirrors test_retrieval_live_c5.py) and the
# temp World fixture every handshake/binding proof is pointed at
# ---------------------------------------------------------------------------------

_REPO_COSMOS_BASELINE: dict[str, tuple[int, int]] = {}
_REPO_SENTINELS_BASELINE: dict[str, str | None] = {}
_FIXTURE_ROOT: Path | None = None
_FIXTURES: list[Path] = []

FIXTURE_COMMIT_MESSAGE = (
    "LC1.21 world fixture: registered sources + obligation ledger\n"
    "\n"
    "Plan: docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md\n"
    "Work-Unit: LC1.21\n"
)


def _cosmos_snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Snapshot ``<root>/.cosmos``: rglob file/dir list + size + st_mtime_ns.

    Directories are included (a created/removed child changes the parent's
    mtime), reads never change mtime, so any write by this module shows up
    as a diff.
    """
    base = root / ".cosmos"
    snap: dict[str, tuple[int, int]] = {}
    if not base.exists():
        return snap
    for path in sorted(base.rglob("*")):
        try:
            st = path.stat()
        except OSError:  # vanished mid-walk: still a signal
            snap[str(path.relative_to(base))] = (-1, -1)
            continue
        snap[str(path.relative_to(base))] = (st.st_size, st.st_mtime_ns)
    return snap


def _snapshot_diff(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> str:
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
    parts = []
    if added:
        parts.append(f"created: {added[:8]}")
    if removed:
        parts.append(f"removed: {removed[:8]}")
    if changed:
        parts.append(f"modified: {changed[:8]}")
    return "; ".join(parts) or "(no key diff — nested mtime change)"


def _git_at(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    return (proc.stdout or "").strip()


def _world_fixture() -> Path:
    """Build (once per module) the World the handshake proofs bind to — in a
    TEMP root, never against the checkout under test.

    Coordinator fix-forward (2026-09-28): bootstrapping REPO_ROOT created
    ``.cosmos/{graph,first-inspection,actor-scripts,learning}.json`` in a
    pristine shard (tripping ``cosmos pollution guard.repository .cosmos
    unchanged``) and would rewrite an operator's real World files. The fixture
    is instead:

    * a temp git root holding read-only copies of exactly what the binding
      derives facts from (the nine registered source documents, the whole
      ``governance/`` tree with its obligation ledger + sources registry +
      scope-freeze policy, README, .gitignore), committed with the real
      ``Plan:``/``Work-Unit: LC1.21`` trailers so plan-before-code and the
      work-unit derivation read a real committed plan at HEAD;
    * bootstrapped through the product's own ``bootstrap_developer_project``
      (designed for throwaway roots), so the manifest, world graph and
      first-inspection state are genuine product output — inside the temp
      root only.
    """
    global _FIXTURE_ROOT
    if _FIXTURE_ROOT is not None:
        return _FIXTURE_ROOT

    from tools import cosmos_obligations as obl
    from tools.cosmos15_operator import bootstrap_developer_project

    root = Path(tempfile.mkdtemp(prefix="lc121-world-"))
    _FIXTURES.append(root)

    # Read-only copies of the repository state the binding reads.
    for rel in (".gitignore", "README.md"):
        shutil.copy2(REPO_ROOT / rel, root / rel)
    for source in obl.load_sources(REPO_ROOT):
        rel = str(source.get("path"))
        src = REPO_ROOT / rel
        if not src.is_file():
            continue
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    shutil.copytree(REPO_ROOT / "governance", root / "governance")

    # Real git root, committed with the real trailers (the binding and the
    # plan gate read HEAD:<plan> and the Work-Unit trailer from here).
    def _git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(root), *args],
            check=True, capture_output=True, timeout=120,
        )

    _git("init", "-q")
    _git("add", "-A")
    _git(
        "-c", "user.email=lc121-fixture@invalid", "-c", "user.name=lc121-fixture",
        "commit", "-q", "-m", FIXTURE_COMMIT_MESSAGE,
    )

    # Product bootstrap: manifest + world graph inside the temp root only.
    bootstrap_developer_project(root, name="Cosmos")
    _FIXTURE_ROOT = root
    return root


def setUpModule() -> None:  # noqa: N802 - unittest hook name
    global _REPO_COSMOS_BASELINE, _REPO_SENTINELS_BASELINE
    _REPO_COSMOS_BASELINE = _cosmos_snapshot(REPO_ROOT)
    _REPO_SENTINELS_BASELINE = _sentinel_hashes()


def tearDownModule() -> None:  # noqa: N802 - unittest hook name
    after = _cosmos_snapshot(REPO_ROOT)
    sentinel_after = _sentinel_hashes()
    failures = []
    if after != _REPO_COSMOS_BASELINE:
        failures.append(
            "repository .cosmos changed: " + _snapshot_diff(_REPO_COSMOS_BASELINE, after)
        )
    if sentinel_after != _REPO_SENTINELS_BASELINE:
        failures.append(
            "governance sentinel changed: "
            + str({k: (_REPO_SENTINELS_BASELINE[k], sentinel_after[k])
                   for k in sentinel_after if sentinel_after[k] != _REPO_SENTINELS_BASELINE[k]})
        )
    for fixture in list(_FIXTURES):
        shutil.rmtree(fixture, ignore_errors=True)
    _FIXTURES.clear()
    print(
        "[test_mcp_live_c4b] repository .cosmos fingerprint: "
        f"{len(_REPO_COSMOS_BASELINE)} path(s) baseline, {len(after)} after -> "
        + ("ZERO delta" if after == _REPO_COSMOS_BASELINE else "CHANGED (see error)")
    )
    if failures:
        raise AssertionError("; ".join(failures))


class _WireTestCase(unittest.TestCase):
    client: StdioMcpClient
    fixture: Path
    _sentinels_before: dict[str, str | None]
    _status_before: set[str]

    @classmethod
    def _open(cls, env: dict[str, str], name: str) -> None:
        # The server runs INSIDE the temp World fixture: binding/graph facts
        # resolve there, and nothing in this class can create or rewrite the
        # repository's own .cosmos (asserted by the module-level fingerprint).
        cls.fixture = _world_fixture()
        cls._sentinels_before = _sentinel_hashes()
        cls._status_before = _tracked_status()
        cls.client = StdioMcpClient(env, name=name, cwd=cls.fixture)

    @classmethod
    def _close(cls) -> None:
        client = getattr(cls, "client", None)
        if client is not None:
            client.close()
        after = _sentinel_hashes()
        assert after == cls._sentinels_before, (
            f"[{cls.__name__}] governed sentinel files changed during the run: "
            f"{ {k: (cls._sentinels_before[k], after[k]) for k in after if after[k] != cls._sentinels_before[k]} }"
        )
        assert _tracked_status() == cls._status_before, (
            f"[{cls.__name__}] tracked/untracked workspace state changed during the run"
        )

    def assert_project_block(self, block: dict[str, Any], root: Path) -> None:
        """The handshake's structured block is project-first (M3.2): world and HEAD, no governance."""
        self.assertTrue(block.get("bound"), f"binding block is not bound: {block}")
        expected_world = json.loads((root / "cosmos.environment.json").read_text(encoding="utf-8")).get("environment_id")
        self.assertEqual(block.get("world"), expected_world)
        self.assertEqual(block.get("project_root"), str(root))
        self.assertEqual(block.get("head"), _git_at(root, "rev-parse", "HEAD"))
        for governance_key in ("plan", "wave", "work_unit", "obligation_error", "obligations"):
            self.assertNotIn(governance_key, block, f"{governance_key} is governance and must not ride the handshake")

    def assert_binding_block(self, block: dict[str, Any], root: Path) -> None:
        """The six binding elements, each cross-checked against the durable
        source it claims to come from — at ``root``, the World the server was
        actually bound to (the temp fixture)."""
        from tools import cosmos_obligations as obl

        self.assertTrue(block.get("bound"), f"binding block is not bound: {block}")
        manifest = root / "cosmos.environment.json"
        self.assertTrue(manifest.is_file(), "the fixture World must have a manifest")
        expected_world = json.loads(manifest.read_text(encoding="utf-8")).get("environment_id")
        self.assertEqual(block.get("world"), expected_world)
        self.assertEqual(block.get("project_root"), str(root))

        head = _git_at(root, "rev-parse", "HEAD")
        self.assertEqual(block.get("head"), head, "HEAD in the binding must be the real HEAD")

        plan = block.get("plan")
        self.assertTrue(plan, "binding must name the active plan")
        registered = {str(s.get("path")) for s in obl.load_sources(root)}
        self.assertIn(plan, registered, "binding plan must be an active registered plan source")
        self.assertEqual(_git_at(root, "cat-file", "-e", f"HEAD:{plan}"), "",
                         "plan must be committed at HEAD")
        self.assertTrue(block.get("plan_registered"))

        self.assertEqual(block.get("wave"), obl.active_wave(root),
                         "wave must equal the wave derived from the obligation ledger")

        work_unit = block.get("work_unit")
        sources = block.get("work_unit_sources") or {}
        self.assertTrue(work_unit, "binding must name a work-unit")
        self.assertIn(work_unit,
                      {sources.get("head_commit_trailer"), *sources.get("in_progress_obligations", [])},
                      "work-unit must come from a declared durable source")

        freshness = block.get("freshness") or {}
        collected = datetime.fromisoformat(freshness["collected_at"])
        self.assertLess(abs((datetime.now(timezone.utc) - collected).total_seconds()), 600,
                        "freshness timestamp must be live")
        state_revision = freshness.get("state_revision")
        self.assertEqual(bool(freshness.get("world_stale")), bool(head) and state_revision != head,
                         "world_stale must be derived, not hard-coded")


class HandshakeWireTests(_WireTestCase):
    """The real handshake at the product's default binding budget: the
    structured block always rides initialize, the rendered text is bounded
    (never hanging a host), and the full shared binding text rides the
    ``cosmos_bind_context`` exchange in test_06."""

    @classmethod
    def setUpClass(cls) -> None:
        temp = tempfile.TemporaryDirectory(prefix="lc121-handshake-")
        cls._temp = temp
        env = wire_env(
            COSMOS_MCP_GATEWAY_DB=str(Path(temp.name) / "gateway" / "runtime.sqlite3"),
            COSMOS_EVIDENCE_ROOT=str(Path(temp.name) / "evidence"),
            COSMOS_STUDIO_EFFECT_LOG=str(Path(temp.name) / "effect-log.jsonl"),
        )
        cls._open(env, "handshake")
        cls.started = time.monotonic()
        cls.initialize = cls.client.request("initialize", {}, timeout=120)
        cls.init_elapsed = time.monotonic() - cls.started
        cls.client.notify("notifications/initialized")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._close()
        cls._temp.cleanup()

    def test_01_initialize_is_a_real_jsonrpc_response(self):
        response = self.initialize
        self.assertNotIn("error", response)
        self.assertEqual(response["jsonrpc"], "2.0")
        result = response["result"]
        self.assertEqual(result["protocolVersion"], "2024-11-05")
        self.assertEqual(result["serverInfo"]["name"], "cosmos-mcp-server")
        self.assertIn("tools", result["capabilities"])

    def test_02_initialize_carries_the_world_binding_block(self):
        block = self.initialize["result"].get("cosmos")
        self.assertIsInstance(block, dict, "initialize must carry the structured Cosmos binding")
        self.assert_project_block(block, self.fixture)
        self.assertIn(block.get("text_status"), {"live", "budget_exceeded"},
                      "the handshake must report how the binding text was obtained")

    def test_03_initialize_is_bounded_and_says_so_honestly(self):
        # This repository's fact collection takes minutes (248 remote branches
        # of local git in branch audit), so the default 25s budget must show:
        # a bounded handshake, an explicit degradation message, and a pointer
        # to the full binding — never a silent hang and never an invented text.
        result = self.initialize["result"]
        instructions = result["instructions"]
        self.assertTrue(instructions.strip())
        if result["cosmos"]["text_status"] == "live":
            self.assertIn("Cosmos world", instructions)
            self.assertIn(_git_at(self.fixture, "rev-parse", "HEAD")[:12], instructions)
        else:
            self.assertIn("did not assemble within", instructions)
            self.assertIn("cosmos_bind_context", instructions)
            self.assertIn("cosmos.py brief", instructions)
        self.assertLess(self.init_elapsed, 60.0,
                        "initialize must return inside the binding-text budget (default 25s)")

    def test_04_notification_then_ping_and_unknown_method(self):
        # notifications/initialized must produce no reply: the very next line
        # the client sees is the ping response with its own id.
        ping = self.client.request("ping", timeout=30)
        self.assertEqual(ping["result"], {})
        unknown = self.client.request("definitely/not/a-method", timeout=30)
        self.assertEqual(unknown["error"]["code"], -32601)

    def test_05_tools_list_matches_the_server_catalog(self):
        from tools import cosmos_mcp_server as server

        response = self.client.request("tools/list", timeout=30)
        wire_names = {tool["name"] for tool in response["result"]["tools"]}
        self.assertEqual(wire_names, set(server.CORE_TOOL_NAMES),
                         "by default the wire advertises the core tools, and nothing else")
        for tool in response["result"]["tools"]:
            self.assertEqual(tool["inputSchema"]["type"], "object", tool["name"])

    def test_06_bind_context_returns_the_full_shared_binding_on_the_wire(self):
        # Runs the full shared binding against the fixture World (which has no
        # remote, so the branch-audit fact cannot stall on the network); the
        # generous bound keeps a genuine hang detectable without flaking.
        payload = self.client.call_tool("cosmos_bind_context", {}, timeout=300)
        self.assertFalse(payload["__isError"])
        self.assertTrue(payload["bound"])
        self.assertEqual(Path(payload["project_root"]).resolve(), self.fixture,
                         "the binding must resolve to the World the server runs in")
        self.assertTrue(payload["current_task"], "binding must name the current task")
        # Default output is project-first: no governance fields.
        self.assertNotIn("world_binding", payload)
        self.assertNotIn("obligations", payload)
        text = payload["text"]
        self.assertIn("Cosmos world", text)
        self.assertIn(_git_at(self.fixture, "rev-parse", "HEAD")[:12], text)
        self.assertIn("Current task:", text)
        # The governance view is still available on request, with the full shared rendering.
        governance = self.client.call_tool("cosmos_bind_context", {"detail": "governance"}, timeout=300)
        self.assertIn("World:", governance["text"])
        self.assertIn("Working tree:", governance["text"])
        self.assert_binding_block(governance["world_binding"], self.fixture)


# ---------------------------------------------------------------------------------
# Governed tool completion: every exposed tool driven live, honestly marked
# ---------------------------------------------------------------------------------

CaseResult = tuple[bool, str]  # (passed, honest live-status label)


def _expect(condition: bool, status_when_ok: str, status_when_bad: str) -> CaseResult:
    return (bool(condition), status_when_ok if condition else status_when_bad)


class GovernedToolWireTests(_WireTestCase):
    """One real session drives every exposed tool with representative
    arguments and records its real governed decision."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._temp = tempfile.TemporaryDirectory(prefix="lc121-tools-")
        root = Path(cls._temp.name)
        cls.scratch = root / "scratch"
        cls.scratch.mkdir()
        cls.evidence_root = root / "evidence"
        env = wire_env(
            COSMOS_MCP_GOVERNANCE="1",
            COSMOS_MCP_BINDING_BUDGET="0.5",
            COSMOS_MCP_GATEWAY_DB=str(root / "gateway" / "runtime.sqlite3"),
            COSMOS_EVIDENCE_ROOT=str(cls.evidence_root),
            COSMOS_STUDIO_EFFECT_LOG=str(root / "effect-log.jsonl"),
        )
        cls._open(env, "tools")
        cls.client.request("initialize", {}, timeout=60)
        cls.table: dict[str, dict[str, Any]] = {}

    @classmethod
    def tearDownClass(cls) -> None:
        out = os.environ.get("COSMOS_MCP_TABLE_OUT")
        if out:
            Path(out).write_text(
                json.dumps(cls.table, indent=2, sort_keys=True), encoding="utf-8"
            )
        cls._close()
        cls._temp.cleanup()

    def _single_shot_cases(self) -> dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], CaseResult]]]:
        scratch = str(self.scratch)
        return {
            "cosmos_open": (
                {"url": ""},
                lambda p: _expect(
                    p.get("is_error") and "url argument is required" in str(p.get("error")),
                    "input-validated; clone path needs network egress (not exercised here)",
                    "fabricated or missing validation",
                ),
            ),
            "cosmos_remember": (
                {"statement": "Live wire test fact for the remember tool.", "kind": "fact", "about": ["tests"]},
                lambda p: _expect(
                    not p.get("is_error") and p.get("status") in ("stored", "existing"),
                    "live: stored (or deduplicated) in this World's cosmos-memory.jsonl",
                    "remember did not store the fact",
                ),
            ),
            "cosmos_bind": (
                {"task": "change how login sessions expire"},
                lambda p: _expect(
                    not p.get("is_error") and isinstance(p.get("items"), list) and bool(p.get("text")),
                    "live: task-bound items from this World, with reasons and an explicit exclusion count",
                    "no items or text for a task",
                ),
            ),
            "cosmos_search": (
                {"query": "binding"},
                lambda p: _expect(
                    (p.get("is_error") and "retrieval" in str(p.get("error", "")).lower())
                    or isinstance(p.get("count"), int)
                    or bool(p.get("chunks")) or bool(p.get("results")),
                    "live: real index results, or honest index-missing error with fallback",
                    "unrecognized payload (neither results nor an honest error)",
                ),
            ),
            "cosmos_query": (
                {"where": {"record_type": "node"}, "limit": 5},
                lambda p: _expect(
                    isinstance(p.get("count"), int) and isinstance(p.get("records"), list)
                    and not p.get("is_error"),
                    "live read-only graph query",
                    "graph query failed",
                ),
            ),
            "cosmos_tool": (
                {},
                lambda p: _expect(
                    isinstance(p.get("count"), int) and isinstance(p.get("capabilities"), list)
                    and not p.get("is_error"),
                    "live capability catalog read",
                    "catalog read failed",
                ),
            ),
            "cosmos_act": (
                {"action": "file_write", "target": "docs/safe.md"},
                lambda p: _expect(
                    p.get("authorized") is True and p.get("verdict") == "PERMITTED",
                    "delegates to the real effect gateway (allow)",
                    "act delegation no longer reaches the gateway",
                ),
            ),
            "cosmos_propose_effect": (
                {"action": "file_write", "target": "docs/safe.md"},
                lambda p: _expect(
                    p.get("authorized") is True and (p.get("effect_gateway") or {}).get("result") == "allow",
                    "real gateway allow (boundary + AuthorizationGateway)",
                    "gateway did not decide an allow",
                ),
            ),
            "cosmos_record_evidence": (
                {"task_id": "LC1.21-wire-probe", "evidence_type": "live_wire_proof",
                 "details": {"worker": "C4b", "ok": True}},
                lambda p: _expect(
                    p.get("stored") is True and "digest" in p
                    and Path(p.get("storage_path", "")).is_file(),
                    "live durable append to the redirected evidence store",
                    "evidence not durably stored",
                ),
            ),
            "cosmos_report_blocker": (
                {"task_ref": "LC1.21", "blocker_claim": "wire probe claim",
                 "decision_needed": "probe of the evidence gate"},
                lambda p: _expect(
                    "BLOCKER EVALUATION ERROR" not in str(p.get("verdict", ""))
                    and ("intercepted" in p or "verdict" in p),
                    "real Blocker Gate decision (insufficient evidence → intercepted)",
                    "blocker gate did not decide",
                ),
            ),
            "cosmos_topology_show": (
                {"root": scratch},
                lambda p: _expect(
                    p.get("governed") is False and p.get("message"),
                    "live: honestly reports no governed topology",
                    "topology probe failed",
                ),
            ),
            "cosmos_deploy_reconcile": (
                {"root": scratch, "output": "Deployed to https://probe.example.com"},
                lambda p: _expect(
                    isinstance(p.get("status"), str) and p.get("schema"),
                    f"live reconciler verdict ({p.get('status')})",
                    "reconciler did not decide",
                ),
            ),
        }

    def test_01_every_single_shot_tool_is_driven_live(self):
        from tools import cosmos_mcp_server as server

        cases = self._single_shot_cases()
        for name, (args, check) in cases.items():
            with self.subTest(tool=name):
                payload = self.client.call_tool(name, args, timeout=120)
                passed, status = check(payload)
                self.table[name] = {
                    "invocation": args, "live_status": status, "passed": passed,
                    "governance_path": self._governance_path(name),
                }
                self.assertTrue(passed, f"{name}: {status} — payload keys {sorted(payload)}")
                self.assertNotEqual(payload.get("error"), f"unknown tool: {name}")

        listed = self.client.request("tools/list", timeout=30)
        wire_names = {tool["name"] for tool in listed["result"]["tools"]}
        untested = wire_names - set(cases) - {
            "cosmos_bind_context", "cosmos_explain", "cosmos_path",
            "cosmos_lease_mint", "cosmos_lease_verify", "cosmos_override_propose",
            "cosmos_override_resolve", "cosmos_override_ledger", "cosmos_exec",
        }
        self.assertEqual(untested, set(), f"exposed tools with no live case: {sorted(untested)}")

    def test_02_graph_traversal_tools_on_real_nodes(self):
        nodes = self.client.call_tool("cosmos_query", {"where": {"record_type": "node"}, "limit": 5})
        self.assertTrue(nodes["records"], "fixture World must expose at least one node")
        node_id = nodes["records"][0]["id"]

        path_payload = self.client.call_tool("cosmos_path", {"from": node_id, "relation": "children"})
        self.assertIn("edges", path_payload)
        self.assertNotIn("is_error", path_payload)

        explain_payload = self.client.call_tool("cosmos_explain", {"id": node_id})
        self.assertIn("node", explain_payload)
        self.assertIn("outgoing_edges", explain_payload)
        self.assertIn("incoming_edges", explain_payload)

        self.table["cosmos_path"] = {
            "invocation": {"from": node_id, "relation": "children"},
            "live_status": "live read-only traversal", "passed": True,
            "governance_path": "read-only graph",
        }
        self.table["cosmos_explain"] = {
            "invocation": {"id": node_id}, "live_status": "live one-hop explanation",
            "passed": True, "governance_path": "read-only graph",
        }

    def test_03_lease_mint_then_verify_is_a_real_signed_verdict(self):
        minted = self.client.call_tool(
            "cosmos_lease_mint",
            {"root": str(self.scratch), "task_id": "LC1.21", "task_title": "live proof"},
        )
        self.assertTrue(minted.get("minted"), minted)
        lease_id = minted["lease"]["lease_id"]

        verified = self.client.call_tool(
            "cosmos_lease_verify", {"root": str(self.scratch), "lease_id": lease_id}
        )
        self.assertEqual(verified.get("status"), "VALID", verified)
        self.assertFalse(verified.get("governed_capabilities_revoked"), verified)

        forged = self.client.call_tool(
            "cosmos_lease_verify",
            {"root": str(self.scratch), "lease_id": "lease:does-not-exist"},
        )
        self.assertEqual(forged.get("status"), "MISSING", "unknown lease must fail closed")

        self.table["cosmos_lease_mint"] = {
            "invocation": {"root": "scratch", "task_id": "LC1.21"},
            "live_status": "live signed lease minted in the isolated store",
            "passed": True, "governance_path": "Context Authority (DEF-1)",
        }
        self.table["cosmos_lease_verify"] = {
            "invocation": {"root": "scratch", "lease_id": "real + forged"},
            "live_status": "real VALID verdict; unknown lease fails closed MISSING",
            "passed": True, "governance_path": "Context Authority (DEF-1) fail-closed verify",
        }

    def test_04_override_resolve_proceed_is_refused_from_the_mcp_channel(self):
        proposal = self.client.call_tool(
            "cosmos_override_propose",
            {"root": str(self.scratch), "action": "deploy to non-canonical domain",
             "citations": ["docs/governance/OPERATOR-OVERRIDE-AND-FIDELITY.md"],
             "alternatives": ["deploy to canonical domain"], "recommendation": "canonical",
             "consequence": "unreachable deploy"},
        )
        self.assertTrue(proposal.get("proposal_id"), proposal)

        refused = self.client.call_tool(
            "cosmos_override_resolve",
            {"root": str(self.scratch), "proposal_id": proposal["proposal_id"],
             "decision": "proceed", "decider": "wire-probe"},
        )
        self.assertTrue(refused.get("operator_authority_required"), refused)
        self.assertTrue(refused.get("is_error"), "PROCEED from MCP must be refused, not recorded")

        alternative = self.client.call_tool(
            "cosmos_override_resolve",
            {"root": str(self.scratch), "proposal_id": proposal["proposal_id"],
             "decision": "decline", "decider": "wire-probe"},
        )
        self.assertFalse(alternative.get("operator_authority_required"), alternative)

        ledger = self.client.call_tool("cosmos_override_ledger", {"root": str(self.scratch)})
        self.assertIn("records", ledger)
        self.assertIn("integrity", ledger)

        self.table["cosmos_override_propose"] = {
            "invocation": {"root": "scratch"},
            "live_status": "real proposal recorded in the isolated ledger",
            "passed": True, "governance_path": "Operator Override Gate (100% Fidelity)",
        }
        self.table["cosmos_override_resolve"] = {
            "invocation": {"root": "scratch", "decision": "proceed|decline"},
            "live_status": "PROCEED refused (operator authority); DECLINE recorded",
            "passed": True, "governance_path": "channel policy: only the console mints PROCEED",
        }
        self.table["cosmos_override_ledger"] = {
            "invocation": {"root": "scratch"},
            "live_status": "hash-chained ledger queried with integrity verdict",
            "passed": True, "governance_path": "tamper-evident override ledger",
        }

    def test_05_exec_is_fail_closed_without_a_lease(self):
        payload = self.client.call_tool(
            "cosmos_exec",
            {"root": str(self.scratch), "command": "git", "arguments": ["status"]},
            timeout=60,
        )
        self.assertEqual(payload.get("status"), "DENIED", payload)
        self.assertTrue(payload.get("fail_closed"))
        self.assertTrue(payload.get("governed"))
        self.assertIn("lease", str(payload.get("reason", "")).lower())
        self.assertTrue(payload.get("alternative"), "a denial must carry an alternative")
        self.assertTrue(payload.get("decision_question"), "a denial must carry a decision question")

        self.table["cosmos_exec"] = {
            "invocation": {"root": "scratch", "command": "git status"},
            "live_status": "DENIED fail-closed (no context lease) — nothing executed",
            "passed": True,
            "governance_path": "Execution Shim heartbeat → governance → lease → permit",
        }

    @staticmethod
    def _governance_path(name: str) -> str:
        return {
            "cosmos_open": "clone resolver (network-gated)",
            "cosmos_search": "read-only retrieval index",
            "cosmos_query": "read-only graph",
            "cosmos_tool": "read-only catalog",
            "cosmos_act": "delegates to effect gateway",
            "cosmos_propose_effect": "boundary rules + AuthorizationGateway",
            "cosmos_record_evidence": "append-only hash-chained evidence store",
            "cosmos_report_blocker": "Blocker Gate (PV-G1)",
            "cosmos_topology_show": "deployment topology spec",
            "cosmos_deploy_reconcile": "deployment reconciler + override gate",
        }.get(name, "runtime")


# ---------------------------------------------------------------------------------
# Real effect gateway: real request → real decision, tokens stored and verifiable
# ---------------------------------------------------------------------------------


class GatewayAuthorizationWireTests(_WireTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temp = tempfile.TemporaryDirectory(prefix="lc121-gateway-")
        env = wire_env(
            COSMOS_MCP_GOVERNANCE="1",
            COSMOS_MCP_BINDING_BUDGET="0.5",
            COSMOS_MCP_GATEWAY_DB=str(Path(cls._temp.name) / "gateway" / "runtime.sqlite3"),
        )
        cls._open(env, "gateway")
        cls.client.request("initialize", {}, timeout=60)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._close()
        cls._temp.cleanup()

    def test_01_boundary_clear_write_is_allowed_by_the_real_gateway(self):
        payload = self.client.call_tool(
            "cosmos_propose_effect", {"action": "file_write", "target": "docs/safe.md"}
        )
        gateway = payload["effect_gateway"]
        self.assertTrue(payload["authorized"])
        self.assertEqual(payload["verdict"], "PERMITTED")
        self.assertTrue(gateway["evaluated"])
        self.assertEqual(gateway["result"], "allow")
        self.assertEqual(gateway["gate"], "allow")
        self.assertTrue(gateway["recorded"], "the decision must be durably recorded")
        self.assertTrue(gateway["decision_id"].startswith("authz_"))
        self.assertTrue(payload["authorization_token"])
        envelope = payload["capability_envelope"]
        self.assertTrue(envelope["entries"], "the real capability envelope must be returned")
        self.assertEqual(envelope["envelope_digest"], gateway["envelope_digest"])

    def test_02_token_verifies_against_its_stored_decision_and_forgeries_do_not(self):
        minted = self.client.call_tool(
            "cosmos_propose_effect", {"action": "file_write", "target": "docs/safe.md"}
        )["authorization_token"]
        verified = self.client.call_tool("cosmos_propose_effect", {"token": minted})
        self.assertTrue(verified["token_valid"], verified)
        self.assertEqual(verified["decision"]["decision_id"], minted)
        self.assertEqual(verified["decision"]["result"], "allow")
        self.assertTrue(verified["recorded_at"])

        forged = self.client.call_tool("cosmos_propose_effect", {"token": "authz_" + "0" * 32})
        self.assertFalse(forged["token_valid"], "a hand-written token must never validate")

    def test_03_boundary_rules_still_deny_first(self):
        traversal = self.client.call_tool(
            "cosmos_propose_effect", {"action": "file_write", "target": "../../etc/shadow"}
        )
        self.assertFalse(traversal["authorized"])
        self.assertEqual(traversal["violation_code"], "VIOLATION_PATH_TRAVERSAL_DETECTED")
        self.assertFalse(traversal["effect_gateway"]["evaluated"])
        self.assertEqual(traversal["effect_gateway"]["reason"], "boundary_rule_denied")
        self.assertIsNone(traversal.get("authorization_token"))

        ssrf = self.client.call_tool(
            "cosmos_propose_effect",
            {"action": "egress_request", "target": "http://169.254.169.254/latest"},
        )
        self.assertFalse(ssrf["authorized"])
        self.assertEqual(ssrf["violation_code"], "VIOLATION_DNS_SSRF_DETECTED")
        self.assertIsNone(ssrf.get("authorization_token"))

    def test_04_implementation_write_without_plan_is_denied_by_the_real_plan_gate(self):
        payload = self.client.call_tool(
            "cosmos_propose_effect",
            {"action": "file_write", "target": "tools/lc121_probe_unplanned.py"},
        )
        gateway = payload["effect_gateway"]
        self.assertFalse(payload["authorized"])
        self.assertEqual(payload["verdict"], "DENIED")
        self.assertEqual(gateway["result"], "deny")
        self.assertEqual(gateway["gate"], "plan_before_code", gateway)
        self.assertIn("plan_before_code", gateway["reason"])
        self.assertIn("Plan:", gateway["reason"])
        self.assertTrue(gateway["recorded"], "denials are recorded durably too")
        self.assertIsNone(payload.get("authorization_token"))
        self.assertEqual(payload.get("denial_gate"), "plan_before_code")

    def test_05_bound_in_scope_implementation_write_is_allowed_through_all_gates(self):
        payload = self.client.call_tool(
            "cosmos_propose_effect",
            {"action": "file_write", "target": "tools/lc121_probe_bound.py",
             "plan": "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md",
             "work_unit": "LC1.21"},
        )
        self.assertTrue(payload["authorized"], payload.get("reason"))
        self.assertEqual(payload["effect_gateway"]["result"], "allow")

    def test_06_later_wave_activation_is_denied_by_the_real_active_wave_gate(self):
        from tools import cosmos_obligations as obl

        registry = obl.load_registry(REPO_ROOT)
        later_unit = next(
            (str(o.to_dict().get("local_id")) for o in registry.values()
             if str(o.to_dict().get("local_id") or "").startswith("LC2.")),
            None,
        )
        if not later_unit:
            self.skipTest("no LC2 work-unit exists in this checkout to probe LC0.6 with")
        payload = self.client.call_tool(
            "cosmos_propose_effect",
            {"action": "file_write", "target": "tools/lc121_probe_later_wave.py",
             "plan": "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md",
             "work_unit": later_unit},
        )
        gateway = payload["effect_gateway"]
        self.assertFalse(payload["authorized"])
        self.assertEqual(gateway["gate"], "active_wave", gateway)
        self.assertIn("active_wave", gateway["reason"])
        self.assertIsNone(payload.get("authorization_token"))

    def test_07_action_outside_the_channel_envelope_is_denied_by_reference_authorization(self):
        payload = self.client.call_tool(
            "cosmos_propose_effect", {"action": "database_write", "target": "prod-db"}
        )
        gateway = payload["effect_gateway"]
        self.assertFalse(payload["authorized"])
        self.assertEqual(gateway["result"], "deny")
        self.assertEqual(gateway["gate"], "reference_authorization", gateway)
        self.assertEqual(gateway["reason"], "no_applicable_allow")
        # The envelope the caller may actually hold is returned verbatim.
        capabilities = gateway["authority_state"]["capabilities"]
        self.assertTrue(all(cap["grantee_refs"] == ["agent:mcp"] for cap in capabilities))


class GatewayFailClosedWireTests(_WireTestCase):
    """A gateway that cannot be built must deny, never mint."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._temp = tempfile.TemporaryDirectory(prefix="lc121-failclosed-")
        blocker = Path(cls._temp.name) / "not-a-directory"
        blocker.write_text("file where a directory is required", encoding="utf-8")
        env = wire_env(
            COSMOS_MCP_GOVERNANCE="1",
            COSMOS_MCP_BINDING_BUDGET="0.5",
            COSMOS_MCP_GATEWAY_DB=str(blocker / "runtime.sqlite3"),
        )
        cls._open(env, "failclosed")
        cls.client.request("initialize", {}, timeout=60)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._close()
        cls._temp.cleanup()

    def test_proposal_fails_closed_when_the_gateway_cannot_run(self):
        payload = self.client.call_tool(
            "cosmos_propose_effect", {"action": "file_write", "target": "docs/safe.md"}
        )
        self.assertFalse(payload["authorized"])
        self.assertEqual(payload["verdict"], "DENIED")
        self.assertFalse(payload["effect_gateway"]["evaluated"])
        self.assertTrue(payload["effect_gateway"]["fail_closed"])
        self.assertIn("fail-closed", payload["effect_gateway"]["reason"])
        self.assertIsNone(payload.get("authorization_token"))


# ---------------------------------------------------------------------------------
# MCP registration: round-trip, idempotent, non-destructive
# ---------------------------------------------------------------------------------


class RegistrationRoundTripTests(unittest.TestCase):
    """Write config for a harness → parse it back with that harness's own
    format → assert shape; re-register → byte-identical; user config intact."""

    def setUp(self) -> None:
        from tools.cosmos_mcp_registration import _seed_user_config, _user_config_preserved

        self._seed_user_config = _seed_user_config
        self._user_config_preserved = _user_config_preserved
        self._tmp = tempfile.TemporaryDirectory(prefix="lc121-registration-")
        self.addCleanup(self._tmp.cleanup)

    def test_every_harness_round_trips_its_own_format(self):
        try:
            import tomllib
        except ModuleNotFoundError:  # pragma: no cover - py3.10
            import tomli as tomllib  # type: ignore[no-redef]

        from tools.cosmos_mcp_registration import MCP_REGISTRATIONS, register_mcp

        for name, registration in MCP_REGISTRATIONS.items():
            with self.subTest(harness=name):
                root = Path(self._tmp.name) / name
                root.mkdir()
                seed = self._seed_user_config(root, registration)

                first = Path(register_mcp(name, root)["target_file"])
                self.assertEqual(first, root / registration.target)

                # Parse it back with the harness's own parser.
                if first.suffix == ".json":
                    data = json.loads(first.read_text(encoding="utf-8"))
                    entry = data[registration.top_level_key]["cosmos"]
                else:
                    data = tomllib.loads(first.read_text(encoding="utf-8"))
                    entry = data["mcp_servers"]["cosmos"]
                self.assertIsInstance(entry.get("command"), str)
                self.assertTrue(entry["command"])
                self.assertIsInstance(entry.get("args"), list)
                self.assertTrue(entry["args"])
                self.assertIn("tools/cosmos_mcp_server.py", entry["args"])
                if registration.target == ".vscode/mcp.json":
                    self.assertEqual(entry.get("type"), "stdio")

                self.assertTrue(
                    self._user_config_preserved(first, seed),
                    f"{name}: pre-existing user configuration did not survive registration",
                )

                second = Path(register_mcp(name, root)["target_file"])
                self.assertEqual(
                    first.read_bytes(), second.read_bytes(),
                    f"{name}: re-registration is not byte-idempotent",
                )

    def test_probe_reports_passed_idempotent_and_non_destructive_for_every_harness(self):
        from tools.cosmos_mcp_registration import MCP_REGISTRATIONS, render_probe

        for name in MCP_REGISTRATIONS:
            with self.subTest(harness=name):
                probe = render_probe(name)
                self.assertTrue(probe["probe_passed"], probe["probe_error"])
                self.assertTrue(probe["idempotent"], probe)
                self.assertTrue(probe["non_destructive"], probe)

    def test_report_rings_and_fields_stay_honest(self):
        from tools.cosmos_mcp_registration import harness_mcp_report

        report = harness_mcp_report()
        self.assertEqual(report["total"], len(report["registrations"]))
        for name, entry in report["registrations"].items():
            self.assertIn(entry["ring"], {"verified", "probed", "unverified"}, name)
            if entry["detected_on_this_machine"] is not True:
                self.assertNotEqual(entry["ring"], "verified", name)
            self.assertTrue(entry["idempotent"], name)
            self.assertTrue(entry["non_destructive"], name)
        self.assertEqual(set(report["skipped"]), {"antigravity"})

    def test_malformed_user_section_is_refused_not_overwritten(self):
        from tools.cosmos_mcp_registration import register_mcp

        root = Path(self._tmp.name) / "malformed"
        (root / ".cursor").mkdir(parents=True)
        target = root / ".cursor" / "mcp.json"
        target.write_text('{"mcpServers": "user wrote the wrong type"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            register_mcp("cursor", root)
        self.assertEqual(
            target.read_text(encoding="utf-8"),
            '{"mcpServers": "user wrote the wrong type"}',
            "a malformed user config must never be overwritten",
        )

    def test_detect_cli_runs_live_and_reports_json(self):
        from tools.cosmos_mcp_registration import run_mcp_register_cli

        from io import StringIO
        from contextlib import redirect_stdout

        buffer = StringIO()
        with redirect_stdout(buffer):
            code = run_mcp_register_cli(["mcp-detect", "--json"])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertEqual(report["total"], 4)
        self.assertIn("antigravity", report["skipped"])


class ModuleIntegrityTests(unittest.TestCase):
    """Cross-cutting: no silent capability claims in the catalog itself."""

    def test_every_catalog_tool_advertises_a_schema_and_a_real_dispatch_route(self):
        from unittest import mock

        from tools import cosmos_mcp_server as server

        with tempfile.TemporaryDirectory(prefix="lc121-dispatch-") as tmp:
            # Every probe runs against a scratch root so no tool can write into
            # this checkout's .cosmos while proving its route exists; graph and
            # retrieval discovery are pinned to the temp World fixture so an
            # in-process probe can never read a neighbouring checkout either.
            fixture = _world_fixture()
            env = {
                "COSMOS_GRAPH": str(fixture / ".cosmos" / "graph.json"),
                "COSMOS_RETRIEVAL_ROOT": str(fixture),
            }
            with mock.patch.dict(os.environ, env):
                # cosmos_bind_context is exercised over the real wire in
                # HandshakeWireTests.test_06 (it runs the full shared binding);
                # probing it again in-process would just re-pay that cost.
                skip = {"cosmos_bind_context"}
                for tool in server.TOOLS:
                    if tool["name"] in skip:
                        continue
                    with self.subTest(tool=tool["name"]):
                        self.assertEqual(tool["inputSchema"]["type"], "object")
                        self.assertTrue(tool["description"].strip())
                        probe_target: dict[str, Any] = {"root": tmp}
                        if tool["name"] == "cosmos_exec":
                            probe_target["command"] = "git"  # fail-closed answer, not "unknown tool"
                        if tool["name"] == "cosmos_open":
                            probe_target["url"] = ""
                        if tool["name"] == "cosmos_search":
                            probe_target["query"] = "route probe"
                        result = server.dispatch(tool["name"], probe_target)
                        self.assertNotEqual(result.get("error"), f"unknown tool: {tool['name']}")

    def test_effect_gateway_section_is_never_a_silent_absence(self):
        from tools import cosmos_mcp_server as server

        # Every non-boundary proposal response must carry an explicit gateway
        # section: evaluated decision, or an explicit reason it was not run.
        allowed = server.dispatch(
            "cosmos_propose_effect", {"action": "file_write", "target": "docs/x.md"}
        )
        denied = server.dispatch(
            "cosmos_propose_effect", {"action": "file_write", "target": "../../etc/passwd"}
        )
        self.assertTrue(allowed["effect_gateway"]["evaluated"])
        self.assertFalse(denied["effect_gateway"]["evaluated"])
        self.assertEqual(denied["effect_gateway"]["reason"], "boundary_rule_denied")


if __name__ == "__main__":
    unittest.main()
