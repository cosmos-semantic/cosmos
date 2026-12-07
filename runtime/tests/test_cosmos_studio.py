"""Unit tests for Cosmos Studio Desktop Shell & Web Studio (AC-021 & AC-022)."""

import base64
import hashlib
import hmac
import json
import os
import pathlib
import socket
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from tools import cosmos_studio_app
from tools.cosmos_studio_app import run_studio_server, _reset_approval_state


class TestCosmosStudio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # PV-B2: the effect log is now durable on disk; isolate the test run
        # in a temporary file so tests neither pollute the repo nor depend on
        # prior runs.
        fd, cls._effect_log_path = tempfile.mkstemp(
            prefix="studio-effect-log-", suffix=".jsonl"
        )
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = cls._effect_log_path
        # X-157: keep persisted BYOM selections out of the source checkout.
        cls._config_dir = tempfile.TemporaryDirectory(prefix="studio-config-")
        os.environ["COSMOS_STUDIO_CONFIG"] = os.path.join(
            cls._config_dir.name, "config.json")
        cls.server = run_studio_server(port=8768)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        os.environ.pop("COSMOS_STUDIO_CONFIG", None)
        cls._config_dir.cleanup()
        if os.path.exists(cls._effect_log_path):
            os.remove(cls._effect_log_path)

    def setUp(self):
        # P6.02: Reset Studio state so tests don't interfere with each other.
        # X-157: honest default -- no model or harness is selected until an
        # explicit /api/cosmos/swap (or a persisted per-repo selection).
        cosmos_studio_app._STUDIO_STATE["active_model"] = None
        cosmos_studio_app._STUDIO_STATE["active_harness"] = None

    def test_studio_index_serves(self):
        url = "http://127.0.0.1:8768/"
        with urllib.request.urlopen(url, timeout=30) as res:
            self.assertEqual(res.status, 200)
            html = res.read().decode("utf-8")
            # X-163: Studio is a Receipts & Audit Console. The collapsible
            # rail, synchronized window control, receipts table, peek drawer
            # and theme toggle are present; the retired chat/BYOM/3D/DSH
            # surfaces are not.
            self.assertIn("<title>Cosmos Studio</title>", html)
            self.assertIn("Receipts", html)
            self.assertIn("Overview", html)
            self.assertIn('id="studioRail"', html)
            self.assertIn('id="railToggle"', html)
            self.assertIn('id="themeToggle"', html)
            self.assertIn('id="windowControl"', html)
            self.assertIn('data-window="24h"', html)
            self.assertIn('data-window="7d"', html)
            self.assertIn('data-window="30d"', html)
            self.assertIn('data-window="all"', html)
            self.assertIn("All time", html)
            self.assertIn('id="receiptsTable"', html)
            self.assertIn('id="receiptsBody"', html)
            self.assertIn('id="peekDrawer"', html)
            self.assertIn('id="peekTabFormatted"', html)
            self.assertIn('id="peekTabRaw"', html)
            self.assertIn('id="activityChart"', html)
            self.assertIn('id="contractsList"', html)
            self.assertIn('id="modelBody"', html)
            self.assertIn('id="harnessPill"', html)
            self.assertIn("/studio.css", html)
            self.assertIn("/studio.js", html)
            for dead in ('id="promptForm"', "prompt-capsule", "/api/chat/dispatch",
                         "Embed Observatory", "BYOM", "three.js", "DSH Workbench",
                         "3080", "7777", "cdnjs.cloudflare.com", "✨", "token=",
                         "https://", "http://"):
                self.assertNotIn(dead, html, f"retired surface still shipped: {dead}")

    def test_api_modalities_endpoint(self):
        url = "http://127.0.0.1:8768/api/modalities"
        with urllib.request.urlopen(url, timeout=30) as res:
            self.assertEqual(res.status, 200)
            data = json.loads(res.read().decode("utf-8"))
            self.assertIn("profiles", data)
            profiles = data["profiles"]
            self.assertIn("deepseek-v4-pro", profiles)
            self.assertIn("claude-3-7-sonnet", profiles)
            self.assertIn("gemini-2-5-flash", profiles)
            self.assertIn("gpt-4o", profiles)

    def test_api_cosmos_info_serves_workbench_url(self):
        url = "http://127.0.0.1:8768/api/cosmos/info"
        with urllib.request.urlopen(url, timeout=30) as res:
            data = json.loads(res.read().decode("utf-8"))
        # X-157: the dead DSH port-3080 workbench is retired. The keys stay
        # for backwards compatibility, but they never point at a socket.
        self.assertEqual(data["dsh_available"], False)
        self.assertEqual(data["dsh_url"], "")
        self.assertIn("repo_name", data)
        self.assertIn("project_root", data)
        self.assertIn("ground_truth_nodes", data)
        self.assertIn("initialized", data)

    def test_api_chat_dispatch_relays_provider_result(self):
        """The endpoint relays the provider verdict; the provider call is stubbed.

        This test previously issued a live request to a model gateway, so it only
        passed on a machine holding an API key and raised HTTPError on CI.
        Stubbing dispatch_llm keeps what is under test -- routing, status, JSON
        shape -- hermetic and deterministic.
        """
        url = "http://127.0.0.1:8768/api/chat/dispatch"
        stubbed = (200, {"status": "ok", "content": "ok", "model": "gpt-4o-mini"})
        with mock.patch.object(cosmos_studio_app, "dispatch_llm", lambda payload: stubbed):
            req = urllib.request.Request(
                url,
                data=json.dumps({"model": "gpt-4o-mini", "prompt": "Respond with 'ok'."}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as res:
                self.assertEqual(res.status, 200)
                data = json.loads(res.read().decode("utf-8"))
                self.assertEqual(data["status"], "ok")
                self.assertIn("content", data)

    def test_api_chat_dispatch_without_credentials_fails_closed(self):
        """With no provider key the bridge must answer 400, never a silent success."""
        url = "http://127.0.0.1:8768/api/chat/dispatch"
        no_keys = {
            "OPENAI_API_KEY": "",
            "DEEPSEEK_API_KEY": "",
            "ANTHROPIC_API_KEY": "",
            "GEMINI_API_KEY": "",
        }
        req = urllib.request.Request(
            url,
            data=json.dumps({"model": "gpt-4o", "prompt": "hi"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with mock.patch.dict(os.environ, no_keys):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=30)
        self.assertEqual(ctx.exception.status, 400)

    def test_api_workspace_patch(self):
        url = "http://127.0.0.1:8768/api/workspace/patch"
        # Test frozen core path is blocked
        req_blocked = urllib.request.Request(
            url,
            data=json.dumps({"filepath": "docs/VISION.md", "content": "blocked"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req_blocked, timeout=30) as res:
                self.fail("Should have raised 403 for frozen path")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.status, 403)

    def test_api_terminal_exec(self):
        """The terminal bridge runs only under an approved effect (PV-B4).

        Without an approved Studio effect the bridge fails closed (403);
        with one, the command runs on the host's native shell and the
        outcome is reconciled into the durable effect log. The command is
        one PowerShell and /bin/sh agree on; the output is
        whitespace-normalized because PowerShell echoes bare words
        one-per-line where /bin/sh emits a single line.
        """
        url = "http://127.0.0.1:8768/api/terminal/exec"
        command = 'echo "cosmos terminal online"'

        # T2.1: the test operator authenticates as admin for lifecycle calls.
        admin_headers = {
            "Content-Type": "application/json",
            "X-Cosmos-Identity": cosmos_studio_app.mint_identity_token("admin"),
        }

        # Fail-closed: no effect_id, no execution.
        req_denied = urllib.request.Request(
            url,
            data=json.dumps({"command": command}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req_denied, timeout=30)
            self.fail("Should have raised 403 without an approved effect")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.status, 403)

        # Submit + approve the exact effect, then execute.
        submit_req = urllib.request.Request(
            "http://127.0.0.1:8768/api/cosmos/effect/submit",
            data=json.dumps({
                "description": "Run terminal echo",
                "scope": {"action": "terminal.exec", "command": command},
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(submit_req, timeout=30) as res:
            effect_id = json.loads(res.read().decode("utf-8"))["effect_id"]
        approve_req = urllib.request.Request(
            "http://127.0.0.1:8768/api/cosmos/effect/approve",
            data=json.dumps({"effect_id": effect_id}).encode("utf-8"),
            headers=admin_headers,
            method="POST",
        )
        with urllib.request.urlopen(approve_req, timeout=30):
            pass

        req = urllib.request.Request(
            url,
            data=json.dumps({"command": command, "effect_id": effect_id}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as res:
            self.assertEqual(res.status, 200)
            data = json.loads(res.read().decode("utf-8"))
            self.assertEqual(data["exit_code"], 0)
            self.assertIn("cosmos terminal online", " ".join(data["output"].split()))
            self.assertEqual(data["effect_id"], effect_id)
        # Reconciliation: the durable log records the executed outcome.
        events = [e for e in cosmos_studio_app.list_effect_log()
                  if e["effect_id"] == effect_id]
        self.assertTrue(
            any(e["action"] in ("executed", "completed") for e in events),
            [e["action"] for e in events])

    def test_terminal_exec_scope_mismatch_denied(self):
        """An approved effect for one command does not authorize another."""
        url = "http://127.0.0.1:8768/api/terminal/exec"
        # T2.1: authenticate for the lifecycle approve call.
        admin_headers = {
            "Content-Type": "application/json",
            "X-Cosmos-Identity": cosmos_studio_app.mint_identity_token("admin"),
        }
        submit_req = urllib.request.Request(
            "http://127.0.0.1:8768/api/cosmos/effect/submit",
            data=json.dumps({
                "description": "Echo other",
                "scope": {"action": "terminal.exec", "command": "echo other"},
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(submit_req, timeout=30) as res:
            effect_id = json.loads(res.read().decode("utf-8"))["effect_id"]
        approve_req = urllib.request.Request(
            "http://127.0.0.1:8768/api/cosmos/effect/approve",
            data=json.dumps({"effect_id": effect_id}).encode("utf-8"),
            headers=admin_headers,
            method="POST",
        )
        with urllib.request.urlopen(approve_req, timeout=30):
            pass
        req = urllib.request.Request(
            url,
            data=json.dumps({"command": "echo different",
                             "effect_id": effect_id}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=30)
            self.fail("Should have raised 403 for scope mismatch")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.status, 403)
            body = json.loads(e.read().decode("utf-8"))
            self.assertEqual(body["violation"], "VIOLATION_SCOPE_MISMATCH")

    def test_workspace_patch_requires_approved_effect(self):
        """A non-frozen workspace write still requires an approved effect."""
        url = "http://127.0.0.1:8768/api/workspace/patch"
        req = urllib.request.Request(
            url,
            data=json.dumps({"filepath": "_pv_b4_scratch.txt",
                             "content": "should not write"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=30)
            self.fail("Should have raised 403 without an approved effect")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.status, 403)
            body = json.loads(e.read().decode("utf-8"))
            self.assertEqual(body["violation"], "VIOLATION_UNAUTHORIZED_EFFECT")
        self.assertFalse((pathlib.Path(cosmos_studio_app.REPO_ROOT)
                          / "_pv_b4_scratch.txt").exists())

    def test_viewer_assets_serve_and_dead_overlays_are_gone(self):
        for asset in ("studio.js", "studio.css"):
            with urllib.request.urlopen(f"http://127.0.0.1:8768/{asset}", timeout=30) as res:
                self.assertEqual(res.status, 200, f"Failed to serve {asset}")
                self.assertGreater(len(res.read().decode("utf-8")), 50)
        for dead in ("ide.html", "ide.js", "byom_router.js", "modality_guard.js",
                     "subatomic_sidecar.js", "observatory_dock.js"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:8768/{dead}", timeout=30)
            self.assertEqual(ctx.exception.code, 404, f"{dead} is still served")

    # ── P6.02: Studio neutrality and accessibility ──────────────────────

    def test_api_cosmos_world_identity(self):
        """P6.02: World identity endpoint returns a stable graph hash."""
        url = "http://127.0.0.1:8768/api/cosmos/world-identity"
        with urllib.request.urlopen(url, timeout=30) as res:
            self.assertEqual(res.status, 200)
            data = json.loads(res.read().decode("utf-8"))
        self.assertIn("world_hash", data)
        self.assertIn("active_model", data)
        self.assertIn("active_harness", data)
        self.assertIn("detected_harnesses", data)
        self.assertIn("project_name", data)
        self.assertIsNone(data["active_model"])
        self.assertIsNone(data["active_harness"])
        self.assertEqual(len(data["world_hash"]), 64)  # SHA-256 hex

    def test_api_cosmos_swap_preserves_world_identity(self):
        """P6.02 Verification Gate: swapping model/harness must not change
        World identity. The Studio does not own canonical truth."""
        url = "http://127.0.0.1:8768/api/cosmos/swap"
        req = urllib.request.Request(
            url,
            data=json.dumps({"model": "gpt-4o", "harness": "codex-harness"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as res:
            self.assertEqual(res.status, 200)
            data = json.loads(res.read().decode("utf-8"))
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["active_model"], "gpt-4o")
        self.assertEqual(data["active_harness"], "codex-harness")
        self.assertTrue(data["world_identity_preserved"])
        self.assertEqual(data["world_hash_before"], data["world_hash_after"])

    def test_studio_index_accessibility(self):
        """P6.02 Verification Gate: Studio shell has basic accessibility
        landmarks (lang, title, viewport, semantic header/main, no tokens)."""
        url = "http://127.0.0.1:8768/"
        with urllib.request.urlopen(url, timeout=30) as res:
            html = res.read().decode("utf-8")
        self.assertIn('lang="en"', html)
        self.assertIn("<title>", html)
        self.assertIn("viewport", html)
        self.assertIn("<header", html)
        self.assertIn("<main", html)
        self.assertIn("<h1", html)
        self.assertNotIn("token=", html)

    def test_critical_path_interaction(self):
        """P6.02 Verification Gate: critical-path interaction test.

        Full flow: index → cosmos info → modalities → swap model → verify
        World identity preserved after swap.
        """
        base = "http://127.0.0.1:8768"

        # 1. Index serves
        with urllib.request.urlopen(f"{base}/", timeout=30) as res:
            self.assertEqual(res.status, 200)

        # 2. Cosmos info
        with urllib.request.urlopen(f"{base}/api/cosmos/info", timeout=30) as res:
            info = json.loads(res.read().decode("utf-8"))
        self.assertIn("dsh_url", info)

        # 3. Modalities available
        with urllib.request.urlopen(f"{base}/api/modalities", timeout=30) as res:
            mods = json.loads(res.read().decode("utf-8"))
        self.assertIn("profiles", mods)

        # 4. Identity before swap
        with urllib.request.urlopen(f"{base}/api/cosmos/world-identity", timeout=30) as res:
            identity_before = json.loads(res.read().decode("utf-8"))
        hash_before = identity_before["world_hash"]

        # 5. Swap model
        req = urllib.request.Request(
            f"{base}/api/cosmos/swap",
            data=json.dumps({"model": "claude-3-7-sonnet", "harness": "claude-code"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as res:
            swap_result = json.loads(res.read().decode("utf-8"))
        self.assertTrue(swap_result["world_identity_preserved"])

        # 6. Identity after swap — must be identical
        with urllib.request.urlopen(f"{base}/api/cosmos/world-identity", timeout=30) as res:
            identity_after = json.loads(res.read().decode("utf-8"))
        self.assertEqual(hash_before, identity_after["world_hash"])
        self.assertEqual(identity_after["active_model"], "claude-3-7-sonnet")


    # ── P6.03: Model/harness selection experience ──────────────────────

    def test_api_cosmos_selection_endpoint(self):
        """P6.03 Verification Gate: selection endpoint returns models with
        status, capabilities, privacy, cost, latency, constraints, and route."""
        url = "http://127.0.0.1:8768/api/cosmos/selection"
        with urllib.request.urlopen(url, timeout=30) as res:
            self.assertEqual(res.status, 200)
            data = json.loads(res.read().decode("utf-8"))
        self.assertIn("models", data)
        self.assertIn("active_model", data)
        models = data["models"]
        self.assertGreater(len(models), 3)
        for model_id, m in models.items():
            # Every model must carry all selection-experience fields.
            self.assertIn("status", m, f"{model_id} missing status")
            self.assertIn("privacy", m, f"{model_id} missing privacy")
            self.assertIn("route", m, f"{model_id} missing route")
            self.assertIn("cost_per_1m_input", m, f"{model_id} missing cost")
            self.assertIn("cost_per_1m_output", m, f"{model_id} missing cost")
            self.assertIn("latency_tier", m, f"{model_id} missing latency")
            self.assertIn("constraints", m, f"{model_id} missing constraints")
            self.assertIn("credentials_configured", m, f"{model_id} missing creds")
            self.assertIn("modalities", m, f"{model_id} missing modalities")
            self.assertIn("context_window_tokens", m, f"{model_id} missing context window")
            self.assertIn(m["status"], ("certified", "support", "experimental"))
            self.assertIn(m["privacy"], ("cloud", "local"))

    def test_modality_guard_blocks_image_to_text_model(self):
        """P6.03 Verification Gate: pre-dispatch modality guard blocks
        image content sent to a text-only model before any network call."""
        url = "http://127.0.0.1:8768/api/chat/dispatch"
        payload = {
            "model": "deepseek-v4-pro",
            "messages": [
                {"role": "user", "content": [
                    {"type": "text", "text": "What is in this image?"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}},
                ]},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                # Should not reach here — guard must block
                data = json.loads(res.read().decode("utf-8"))
                self.fail("Expected 400 from modality guard, got 200")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 400)
            data = json.loads(e.read().decode("utf-8"))
            self.assertEqual(data.get("blocked_by"), "modality_guard")
            self.assertIn("does not support image", data.get("error", ""))

    def test_modality_guard_allows_text_to_text_model(self):
        """P6.03 Verification Gate: text-only messages pass the guard even
        for text-only models. The request may still fail (no API key) but
        it must NOT be blocked by the modality guard."""
        # Test the guard function directly to isolate from network.
        allowed, reason = cosmos_studio_app._check_modality_support(
            "deepseek-v4-pro",
            [{"role": "user", "content": "Hello, world!"}],
        )
        self.assertTrue(allowed, f"Guard should allow text: {reason}")
        self.assertEqual(reason, "")

    def test_modality_guard_allows_image_to_multimodal_model(self):
        """P6.03 Verification Gate: image content is allowed for models
        that declare 'image' in their modalities."""
        allowed, reason = cosmos_studio_app._check_modality_support(
            "claude-3-7-sonnet",
            [{"role": "user", "content": [
                {"type": "text", "text": "Describe this."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}},
            ]}],
        )
        self.assertTrue(allowed, f"Guard should allow image for multimodal: {reason}")

    def test_route_visibility_in_selection(self):
        """P6.03 Verification Gate: every model in the selection response
        carries an explicit 'route' field so the UI can display the
        route choice alongside the model."""
        url = "http://127.0.0.1:8768/api/cosmos/selection"
        with urllib.request.urlopen(url, timeout=30) as res:
            data = json.loads(res.read().decode("utf-8"))
        for model_id, m in data["models"].items():
            self.assertTrue(m["route"], f"{model_id} has empty route")
            self.assertIsInstance(m["route"], str)

    def test_selection_reflects_active_model_after_swap(self):
        """P6.03 Verification Gate: after a swap, the selection endpoint
        reports the new active model."""
        base = "http://127.0.0.1:8768"
        # Swap to a different model
        req = urllib.request.Request(
            f"{base}/api/cosmos/swap",
            data=json.dumps({"model": "gemini-2-5-flash"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as res:
            self.assertEqual(res.status, 200)

        # Selection should now report gemini as active
        with urllib.request.urlopen(f"{base}/api/cosmos/selection", timeout=30) as res:
            data = json.loads(res.read().decode("utf-8"))
        self.assertEqual(data["active_model"], "gemini-2-5-flash")


class TestCosmosApprovalRecoveryUX(unittest.TestCase):
    """P6.04: Approval, review, and recovery UX."""

    def setUp(self) -> None:
        _reset_approval_state()

    def tearDown(self) -> None:
        _reset_approval_state()

    def _post(self, path: str, payload: dict,
              headers: dict | None = None,
              no_auth: bool = False) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self._port}{path}"
        all_headers = {"Content-Type": "application/json"}
        # T2.1: lifecycle mutations (approve/deny/revoke/recover) require a
        # signed identity token; the test operator authenticates as admin.
        # Submit is an open proposal (inert without approval) and other
        # paths are unaffected. Set no_auth=True for negative tests.
        if (path.startswith("/api/cosmos/effect/")
                and not path.endswith("/submit")
                and not no_auth
                and "X-Cosmos-Identity" not in all_headers):
            all_headers["X-Cosmos-Identity"] = \
                cosmos_studio_app.mint_identity_token("admin")
        if headers:
            all_headers.update(headers)
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=all_headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self._port}{path}", timeout=30) as res:
            return json.loads(res.read().decode("utf-8"))

    def _get_raw(self, path: str,
                 headers: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self._port}{path}", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    @classmethod
    def setUpClass(cls) -> None:
        # W1a.05: setUp/tearDown call _reset_approval_state(), which unlinks
        # the durable effect log. Without this override that is
        # <repo>/.cosmos/studio/effect-log.jsonl, i.e. the operator's World.
        cls._effect_log_dir = tempfile.TemporaryDirectory(prefix="studio-approval-ux-")
        cls.addClassCleanup(cls._effect_log_dir.cleanup)
        env_patch = mock.patch.dict(os.environ, {
            "COSMOS_STUDIO_EFFECT_LOG": os.path.join(cls._effect_log_dir.name, "effect-log.jsonl"),
        })
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        cls._server = run_studio_server(port=8774)
        cls._port = 8774

    @classmethod
    def tearDownClass(cls) -> None:
        cls._server.shutdown()
        cls._server.server_close()
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def test_submit_creates_pending_effect(self) -> None:
        """Submitting an effect creates a pending entry with locked scope."""
        status, data = self._post("/api/cosmos/effect/submit", {
            "description": "Write README.md section",
            "scope": {"action": "write", "path": "README.md"},
        })
        self.assertEqual(status, 201)
        self.assertEqual(data["status"], "pending")
        self.assertIn("effect_id", data)
        self.assertEqual(data["scope"]["action"], "write")

    def test_submit_requires_description_and_scope(self) -> None:
        """Missing description or scope returns 400."""
        status, _ = self._post("/api/cosmos/effect/submit", {"description": ""})
        self.assertEqual(status, 400)

    def test_approve_locks_scope_no_widening(self) -> None:
        """Approving returns the original scope, not a widened one."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Read config",
            "scope": {"action": "read", "path": "config.yaml"},
        })
        eid = sub["effect_id"]
        status, resp = self._post("/api/cosmos/effect/approve", {"effect_id": eid})
        self.assertEqual(status, 200)
        self.assertEqual(resp["approval_status"], "approved")
        self.assertTrue(resp["scope_locked"])
        self.assertEqual(resp["scope"]["action"], "read")

    def test_deny_transitions_to_denied(self) -> None:
        """Denying a pending effect records the decision durably."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Delete file",
            "scope": {"action": "delete", "path": "old.txt"},
        })
        eid = sub["effect_id"]
        status, resp = self._post("/api/cosmos/effect/deny", {"effect_id": eid})
        self.assertEqual(status, 200)
        self.assertEqual(resp["approval_status"], "denied")

    def test_revoke_stops_approved_effect(self) -> None:
        """Revoking an approved effect transitions to revoked."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Run migration",
            "scope": {"action": "execute", "path": "migrate.py"},
        })
        eid = sub["effect_id"]
        self._post("/api/cosmos/effect/approve", {"effect_id": eid})
        status, resp = self._post("/api/cosmos/effect/revoke", {"effect_id": eid})
        self.assertEqual(status, 200)
        self.assertEqual(resp["approval_status"], "revoked")

    def test_recovery_actions_produce_durable_events(self) -> None:
        """Retry, stop, and complete each append a tamper-evident log entry."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Deploy service",
            "scope": {"action": "deploy", "path": "service.yaml"},
        })
        eid = sub["effect_id"]
        self._post("/api/cosmos/effect/approve", {"effect_id": eid})

        for action in ("retry", "stop", "complete"):
            expected = {"retry": "running", "stop": "stopped", "complete": "completed"}
            status, resp = self._post(
                "/api/cosmos/effect/recover",
                {"effect_id": eid, "action": action},
            )
            self.assertEqual(status, 200, f"recover {action} failed")
            self.assertEqual(resp["execution_status"], expected[action])

        # Effect log must contain submit + approved + retry + stop + complete
        log = self._get("/api/cosmos/effect-log")
        events = [e for e in log["events"] if e["effect_id"] == eid]
        actions = [e["action"] for e in events]
        self.assertIn("submitted", actions)
        self.assertIn("approved", actions)
        self.assertIn("retry", actions)
        self.assertIn("stop", actions)
        self.assertIn("complete", actions)

    def test_effect_log_entries_are_sequential(self) -> None:
        """Log entries are hash-chained and the chain verifies (PV-B2)."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Test task",
            "scope": {"action": "read", "path": "test.py"},
        })
        eid = sub["effect_id"]
        self._post("/api/cosmos/effect/approve", {"effect_id": eid})

        log = self._get("/api/cosmos/effect-log")
        events = [e for e in log["events"] if e["effect_id"] == eid]
        timestamps = [e["timestamp"] for e in events]
        self.assertEqual(timestamps, sorted(timestamps))
        sequences = [e["sequence"] for e in log["events"]]
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(len(set(sequences)), len(sequences))
        for event in log["events"]:
            self.assertIn("event_digest", event)
            self.assertIn("previous_chain_digest", event)
            self.assertIn("chain_digest", event)
        verdict = cosmos_studio_app.verify_effect_log()
        self.assertTrue(verdict["valid"], verdict)

    def test_identity_required_for_lifecycle_mutations(self) -> None:
        """T2.1: anonymous principals cannot approve/deny/revoke/recover."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Auth test",
            "scope": {"action": "read", "path": "auth.txt"},
        })
        eid = sub["effect_id"]
        for path in ("/api/cosmos/effect/approve",
                     "/api/cosmos/effect/deny",
                     "/api/cosmos/effect/revoke"):
            status, resp = self._post(path, {"effect_id": eid}, no_auth=True)
            self.assertEqual(status, 401, f"{path} accepted anonymous")
            self.assertEqual(resp["violation"], "VIOLATION_IDENTITY_REQUIRED")

    def test_spoofed_payload_approver_is_ignored(self) -> None:
        """T2.1: payload identity is never authority — the token decides."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Spoof test",
            "scope": {"action": "read", "path": "spoof.txt"},
        })
        eid = sub["effect_id"]
        # No token: the payload claims to be admin but is ignored.
        status, resp = self._post("/api/cosmos/effect/approve",
                                  {"effect_id": eid,
                                   "approver": "cosmos:admin-supreme"},
                                  no_auth=True)
        self.assertEqual(status, 401)
        self.assertEqual(resp["violation"], "VIOLATION_IDENTITY_REQUIRED")

    def test_viewer_role_cannot_approve(self) -> None:
        """T2.1: a valid viewer token lacks effects.approve — 403."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Viewer test",
            "scope": {"action": "read", "path": "v.txt"},
        })
        eid = sub["effect_id"]
        viewer_headers = {
            "Content-Type": "application/json",
            "X-Cosmos-Identity": cosmos_studio_app.mint_identity_token("viewer"),
        }
        status, resp = self._post("/api/cosmos/effect/approve",
                                  {"effect_id": eid}, headers=viewer_headers)
        self.assertEqual(status, 403)
        self.assertIn("lacks permission", resp["error"])

    def test_expired_token_fails_lifecycle_401(self) -> None:
        """T2.1: an expired token cannot authorize effects."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Expiry test",
            "scope": {"action": "read", "path": "exp.txt"},
        })
        eid = sub["effect_id"]
        expired = {"Content-Type": "application/json",
                   "X-Cosmos-Identity":
                       cosmos_studio_app.mint_identity_token(
                           "admin", ttl_seconds=-10)}
        status, resp = self._post("/api/cosmos/effect/approve",
                                  {"effect_id": eid}, headers=expired)
        self.assertEqual(status, 401)
        self.assertEqual(resp["violation"], "VIOLATION_IDENTITY_TOKEN_INVALID")

        log = self._get("/api/cosmos/effect-log")
        events = [e for e in log["events"] if e["effect_id"] == eid]
        timestamps = [e["timestamp"] for e in events]
        self.assertEqual(timestamps, sorted(timestamps))
        sequences = [e["sequence"] for e in log["events"]]
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(len(set(sequences)), len(sequences))
        for event in log["events"]:
            self.assertIn("event_digest", event)
            self.assertIn("previous_chain_digest", event)
            self.assertIn("chain_digest", event)
        verdict = cosmos_studio_app.verify_effect_log()
        self.assertTrue(verdict["valid"], verdict)

    def test_chat_dispatch_reconciles_into_durable_log(self) -> None:
        """PV-B4: chat dispatch is an observational effect — reconciled into
        the durable log so model dispatch is visible and attributable."""
        stubbed = (200, {"status": "ok", "content": "ok", "model": "gpt-4o-mini"})
        with mock.patch.object(cosmos_studio_app, "dispatch_llm",
                               lambda payload: stubbed):
            self._post("/api/chat/dispatch",
                       {"model": "gpt-4o-mini", "prompt": "hi"})
        events = [e for e in cosmos_studio_app.list_effect_log()
                  if e["action"] == "chat.dispatch"]
        self.assertTrue(events)
        self.assertEqual(events[-1]["scope"]["model"], "gpt-4o-mini")

    def test_effect_log_survives_process_restart(self) -> None:
        """PV-B2: the durable log outlives the in-memory chain cache."""
        _, sub1 = self._post("/api/cosmos/effect/submit", {
            "description": "Before restart",
            "scope": {"action": "read", "path": "a.txt"},
        })
        # Simulate a process restart: the in-memory chain cache is dropped;
        # the on-disk log is the authority and the chain continues from it.
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        _, sub2 = self._post("/api/cosmos/effect/submit", {
            "description": "After restart",
            "scope": {"action": "read", "path": "b.txt"},
        })
        log = self._get("/api/cosmos/effect-log")
        ids = {e["effect_id"] for e in log["events"]}
        self.assertIn(sub1["effect_id"], ids)
        self.assertIn(sub2["effect_id"], ids)
        restarted = [e for e in log["events"] if e["effect_id"] == sub2["effect_id"]]
        self.assertEqual(restarted[0]["sequence"],
                         max(e["sequence"] for e in log["events"]))
        verdict = cosmos_studio_app.verify_effect_log()
        self.assertTrue(verdict["valid"], verdict)

    def test_effect_log_tamper_detection(self) -> None:
        """PV-B2: modifying a recorded event breaks chain verification."""
        old_override = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        fd, tampered_path = tempfile.mkstemp(
            prefix="studio-effect-log-tamper-", suffix=".jsonl"
        )
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = tampered_path
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        try:
            self._post("/api/cosmos/effect/submit", {
                "description": "Integrity check",
                "scope": {"action": "read", "path": "secret.txt"},
            })
            with open(tampered_path, "r", encoding="utf-8") as handle:
                lines = handle.read().splitlines()
            record = json.loads(lines[0])
            record["action"] = "forged-action"
            lines[0] = json.dumps(record, sort_keys=True, separators=(",", ":"))
            with open(tampered_path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
            verdict = cosmos_studio_app.verify_effect_log()
            self.assertFalse(verdict["valid"])
            self.assertEqual(verdict["broken_at_sequence"], 1)
        finally:
            cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
            if old_override is None:
                os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            else:
                os.environ["COSMOS_STUDIO_EFFECT_LOG"] = old_override
            if os.path.exists(tampered_path):
                os.remove(tampered_path)

    def test_approve_non_pending_returns_409(self) -> None:
        """Approving an already-decided effect is rejected."""
        _, sub = self._post("/api/cosmos/effect/submit", {
            "description": "Read file",
            "scope": {"action": "read", "path": "data.txt"},
        })
        eid = sub["effect_id"]
        self._post("/api/cosmos/effect/deny", {"effect_id": eid})
        status, _ = self._post("/api/cosmos/effect/approve", {"effect_id": eid})
        self.assertEqual(status, 409)

    def test_pending_approvals_listed(self) -> None:
        """The approvals endpoint shows only pending effects."""
        _, sub1 = self._post("/api/cosmos/effect/submit", {
            "description": "Task A",
            "scope": {"action": "read", "path": "a.txt"},
        })
        self._post("/api/cosmos/effect/submit", {
            "description": "Task B",
            "scope": {"action": "read", "path": "b.txt"},
        })
        self._post("/api/cosmos/effect/approve", {"effect_id": sub1["effect_id"]})

        data = self._get("/api/cosmos/approvals")
        pending_ids = [e["effect_id"] for e in data["pending"]]
        self.assertEqual(len(data["pending"]), 1)

    # -- PV-B3: Studio admin identity boundary --------------------------------

    def test_anonymous_requests_are_read_only_viewer(self) -> None:
        """No token: reads allowed (viewer), mutations denied (fail-closed)."""
        status, _ = self._get_raw("/api/cosmos/admin/members")
        self.assertEqual(status, 200)  # viewer holds members.read
        status, _ = self._post("/api/cosmos/admin/members/add", {
            "id": "rogue-001", "name": "Rogue", "role": "admin",
        })
        self.assertEqual(status, 403)  # viewer lacks members.write

    def test_signed_admin_token_grants_admin(self) -> None:
        token = cosmos_studio_app.mint_identity_token("admin")
        status, resp = self._post(
            "/api/cosmos/admin/members/add",
            {"id": "id-001", "name": "Identified", "role": "viewer"},
            headers={"X-Cosmos-Identity": token},
        )
        self.assertEqual(status, 200)
        self.assertEqual(resp["member"]["id"], "id-001")

    def test_tampered_token_fails_closed_401(self) -> None:
        token = cosmos_studio_app.mint_identity_token("admin")
        payload_b64, sig = token.split(".", 1)
        forged = payload_b64 + "." + ("0" * len(sig))
        status, resp = self._get_raw(
            "/api/cosmos/admin/members",
            headers={"X-Cosmos-Identity": forged},
        )
        self.assertEqual(status, 401)
        self.assertEqual(resp["violation"], "VIOLATION_IDENTITY_TOKEN_INVALID")

    def test_expired_token_fails_closed_401(self) -> None:
        token = cosmos_studio_app.mint_identity_token("admin", ttl_seconds=-10)
        status, resp = self._get_raw(
            "/api/cosmos/admin/members",
            headers={"X-Cosmos-Identity": token},
        )
        self.assertEqual(status, 401)
        self.assertEqual(resp["violation"], "VIOLATION_IDENTITY_TOKEN_INVALID")

    def test_unknown_role_token_fails_closed_401(self) -> None:
        """A correctly signed token claiming a nonexistent role is rejected."""
        payload = {
            "sub": "attacker", "role": "superadmin",
            "iat": 0, "exp": 9999999999, "jti": "jti-unknown-role",
        }
        payload_b64 = base64.urlsafe_b64encode(
            json.dumps(payload, sort_keys=True).encode("utf-8")
        ).decode("ascii")
        signature = hmac.new(
            cosmos_studio_app._identity_secret().encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        status, resp = self._get_raw(
            "/api/cosmos/admin/members",
            headers={"X-Cosmos-Identity": f"{payload_b64}.{signature}"},
        )
        self.assertEqual(status, 401)
        self.assertEqual(resp["violation"], "VIOLATION_IDENTITY_TOKEN_INVALID")

    def test_role_header_ignored_without_dev_flag(self) -> None:
        """The raw X-Cosmos-Role header no longer grants authority."""
        status, _ = self._post(
            "/api/cosmos/admin/members/add",
            {"id": "hdr-001", "name": "Header", "role": "viewer"},
            headers={"X-Cosmos-Role": "admin"},
        )
        self.assertEqual(status, 403)

    def test_role_header_dev_mode_still_works(self) -> None:
        """COSMOS_STUDIO_TRUST_ROLE_HEADER=1 re-enables the explicit dev shim."""
        old = os.environ.get("COSMOS_STUDIO_TRUST_ROLE_HEADER")
        os.environ["COSMOS_STUDIO_TRUST_ROLE_HEADER"] = "1"
        try:
            status, resp = self._post(
                "/api/cosmos/admin/members/add",
                {"id": "dev-001", "name": "Dev", "role": "viewer"},
                headers={"X-Cosmos-Role": "admin"},
            )
            self.assertEqual(status, 200)
        finally:
            if old is None:
                os.environ.pop("COSMOS_STUDIO_TRUST_ROLE_HEADER", None)
            else:
                os.environ["COSMOS_STUDIO_TRUST_ROLE_HEADER"] = old

    def test_secret_reconfiguration_invalidates_tokens(self) -> None:
        """Tokens minted under a previous secret fail closed (restart case)."""
        token = cosmos_studio_app.mint_identity_token("admin")
        old_secret = cosmos_studio_app._IDENTITY_SECRET_CACHE
        try:
            cosmos_studio_app._IDENTITY_SECRET_CACHE = "different-secret"
            status, resp = self._get_raw(
                "/api/cosmos/admin/members",
                headers={"X-Cosmos-Identity": token},
            )
            self.assertEqual(status, 401)
        finally:
            cosmos_studio_app._IDENTITY_SECRET_CACHE = old_secret

    # -- Package E2 / PV-B4: Gateway runtime proxy & token barrier routing ---

    def test_runtime_proxy_token_barrier_missing_fails_closed(self) -> None:
        """Calling runtime proxy without identity token fails closed with 401."""
        status, resp = self._post("/api/gateway/proxy", {
            "model": "gpt-4o-mini",
            "prompt": "Hello",
        }, no_auth=True)
        self.assertEqual(status, 401)
        self.assertEqual(resp.get("violation"), "VIOLATION_IDENTITY_REQUIRED")

    def test_runtime_proxy_token_barrier_tampered_fails_closed(self) -> None:
        """Calling runtime proxy with tampered token fails closed with 401."""
        token = cosmos_studio_app.mint_identity_token("operator")
        payload_b64, sig = token.split(".", 1)
        forged = payload_b64 + "." + ("0" * len(sig))
        status, resp = self._post("/api/gateway/proxy", {
            "model": "gpt-4o-mini",
            "prompt": "Hello",
        }, headers={"X-Cosmos-Identity": forged}, no_auth=True)
        self.assertEqual(status, 401)
        self.assertEqual(resp.get("violation"), "VIOLATION_IDENTITY_TOKEN_INVALID")

    def test_token_barrier_rejection_is_always_delivered(self) -> None:
        """The 401 must actually reach the client, never vanish into a reset.

        Regression guard for the rejection-delivery blind spot: ``do_POST``
        used to answer before draining the request body, so the OS reset the
        connection on close (Windows WSAECONNABORTED / 10053) while the client
        was still waiting for the status line -- measured 71/300 aborted
        loopback requests, i.e. the fail-closed rejection itself was lost ~24%
        of the time, which is what made this class flaky in the check runner.

        50 attempts give >99.99% power to detect a reintroduced early
        response (0.76^50), and cost well under a second.
        """
        losses: list[str] = []
        for attempt in range(50):
            token = cosmos_studio_app.mint_identity_token("operator")
            payload_b64, sig = token.split(".", 1)
            forged = payload_b64 + "." + ("0" * len(sig))
            try:
                status, resp = self._post("/api/gateway/proxy", {
                    "model": "gpt-4o-mini",
                    "prompt": "x" * 800,
                }, headers={"X-Cosmos-Identity": forged}, no_auth=True)
            except OSError as exc:
                losses.append(f"attempt {attempt}: connection never delivered the rejection ({exc!r})")
                continue
            if status != 401 or resp.get("violation") != "VIOLATION_IDENTITY_TOKEN_INVALID":
                losses.append(f"attempt {attempt}: {status} {resp!r}")
        self.assertEqual(losses, [], f"{len(losses)} of 50 rejections were lost: {losses[:3]}")

    def test_runtime_proxy_token_barrier_expired_fails_closed(self) -> None:
        """Calling runtime proxy with expired token fails closed with 401."""
        token = cosmos_studio_app.mint_identity_token("operator", ttl_seconds=-10)
        status, resp = self._post("/api/gateway/proxy", {
            "model": "gpt-4o-mini",
            "prompt": "Hello",
        }, headers={"X-Cosmos-Identity": token}, no_auth=True)
        self.assertEqual(status, 401)
        self.assertEqual(resp.get("violation"), "VIOLATION_IDENTITY_TOKEN_INVALID")

    def test_runtime_proxy_role_viewer_denied(self) -> None:
        """Viewer role lacks chat.dispatch and is denied 403."""
        token = cosmos_studio_app.mint_identity_token("viewer")
        status, resp = self._post("/api/gateway/proxy", {
            "model": "gpt-4o-mini",
            "prompt": "Hello",
        }, headers={"X-Cosmos-Identity": token}, no_auth=True)
        self.assertEqual(status, 403)
        self.assertEqual(resp.get("violation"), "VIOLATION_PERMISSION_DENIED")

    def test_runtime_proxy_authenticated_operator_succeeds_and_attributes(self) -> None:
        """Authenticated operator routes through proxy and attributes in effect log."""
        token = cosmos_studio_app.mint_identity_token("operator")
        stubbed = (200, {"status": "ok", "content": "hello operator", "model": "gpt-4o-mini"})
        with mock.patch.object(cosmos_studio_app, "dispatch_llm", lambda payload: stubbed):
            status, resp = self._post("/api/gateway/proxy", {
                "model": "gpt-4o-mini",
                "prompt": "Hello proxy",
                "task_ref": "cosmos:task:proxy-test",
                "binding_ref": "bind:123",
            }, headers={"X-Cosmos-Identity": token}, no_auth=True)

        self.assertEqual(status, 200)
        self.assertEqual(resp.get("status"), "ok")
        self.assertEqual(resp.get("routing", {}).get("mode"), "runtime_proxy")
        self.assertEqual(resp.get("routing", {}).get("token_barrier"), "verified")

        events = [e for e in cosmos_studio_app.list_effect_log()
                  if e.get("action") == "chat.dispatch"]
        self.assertTrue(events)
        last = events[-1]
        self.assertEqual(last.get("scope", {}).get("proxy"), True)
        self.assertEqual(last.get("scope", {}).get("token_barrier"), "verified")
        self.assertEqual(last.get("scope", {}).get("resumption"), "bound_resume")
        self.assertEqual(last.get("scope", {}).get("task_ref"), "cosmos:task:proxy-test")

    def test_chat_dispatch_enforce_proxy_blocks_direct_access(self) -> None:
        """When enforce_runtime_proxy is True, direct /api/chat/dispatch fails closed with 403."""
        old_val = cosmos_studio_app._GATEWAY_CONFIG.get("enforce_runtime_proxy", False)
        cosmos_studio_app._GATEWAY_CONFIG["enforce_runtime_proxy"] = True
        try:
            status, resp = self._post("/api/chat/dispatch", {
                "model": "gpt-4o-mini",
                "prompt": "Direct dispatch attempt",
            }, no_auth=True)
            self.assertEqual(status, 403)
            self.assertEqual(resp.get("violation"), "VIOLATION_GATEWAY_PROXY_REQUIRED")
            self.assertEqual(resp.get("target_endpoint"), "/api/gateway/proxy")
        finally:
            cosmos_studio_app._GATEWAY_CONFIG["enforce_runtime_proxy"] = old_val

    def test_admin_gateway_config_get_and_update(self) -> None:
        """Admin can read and update gateway configuration via /api/admin/gateway/config."""
        # Read with viewer/anonymous
        status, resp = self._get_raw("/api/admin/gateway/config")
        self.assertEqual(status, 200)
        self.assertIn("gateway_config", resp)

        # Update with admin token
        admin_token = cosmos_studio_app.mint_identity_token("admin")
        status, resp = self._post("/api/admin/gateway/config", {
            "key": "timeout_seconds",
            "value": 45,
        }, headers={"X-Cosmos-Identity": admin_token}, no_auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(cosmos_studio_app._GATEWAY_CONFIG["timeout_seconds"], 45)

        # Update with viewer token fails 403
        viewer_token = cosmos_studio_app.mint_identity_token("viewer")
        status, resp = self._post("/api/admin/gateway/config", {
            "key": "timeout_seconds",
            "value": 60,
        }, headers={"X-Cosmos-Identity": viewer_token}, no_auth=True)
        self.assertEqual(status, 403)

    def test_defensibility_endpoint_returns_computed_metrics(self) -> None:
        """/api/cosmos/defensibility serves the honest, computed metrics surface."""
        status, resp = self._get_raw("/api/cosmos/defensibility")
        self.assertEqual(status, 200)
        self.assertEqual(resp.get("status"), "ok")
        self.assertIn("epistemic_moat", resp)
        self.assertIn("boundary_enforcement", resp)


class TestCosmosReceiptsViewerAPI(unittest.TestCase):
    """X-161: the three read-only receipt endpoints behind the viewer.

    The server is pointed at a temporary World with a seeded, deliberately
    dirty ledger: the tests prove the endpoints scrub secrets at the boundary,
    bound their rows, filter honestly, and never mutate the ledger.
    """

    SECRET_SUMMARY = (
        "PreToolUse Bash: rm -rf /tmp/x contact harvey@example.com "
        "path C:\\Users\\Harvey\\private\\notes.txt "
        "token=sk-abcdefghijklmnopqrstuvwxyz"
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="studio-receipts-viewer-")
        cls.root = pathlib.Path(cls._tmp.name)
        ledger_dir = cls.root / ".cosmos" / "ledger"
        ledger_dir.mkdir(parents=True)
        rows = [
            {
                "schema": "cosmos.receipt/1",
                "event_id": "evt-1",
                "at": "2026-01-01T00:00:00Z",
                "kind": "contract.created",
                "task_id": "T-1",
                "contract_id": "check:test:abc",
                "harness": "claude-code",
                "model": "claude-3-7-sonnet",
                "summary": "contract created for src/**",
                "details": {"write_allowlist": ["src/**"]},
            },
            {
                "schema": "cosmos.receipt/1",
                "event_id": "evt-2",
                "at": "2026-01-02T00:00:00Z",
                "kind": "guard.blocked",
                "harness": "claude-code",
                "model": "claude-3-7-sonnet",
                "summary": cls.SECRET_SUMMARY,
                "details": {
                    "rules": ["G-01"],
                    "findings": [{"rule_id": "G-01", "reason": "outside assigned folder"}],
                },
            },
            {
                "schema": "cosmos.receipt/1",
                "event_id": "evt-3",
                "at": "2026-01-03T00:00:00Z",
                "kind": "contract.verified",
                "task_id": "T-1",
                "contract_id": "check:test:abc",
                "harness": "claude-code",
                "model": "claude-3-7-sonnet",
                "summary": "check-runner test PASS",
                "details": {"verdict": "PASS"},
            },
            {
                "schema": "cosmos.receipt/1",
                "event_id": "evt-4",
                "at": "2026-01-04T00:00:00Z",
                "kind": "guard.detected",
                "harness": "opencode",
                "model": "deepseek-v4-pro",
                "summary": "PreToolUse Edit: detected",
                "details": {"rules": ["G-02"]},
            },
            {
                "schema": "cosmos.receipt/1",
                "event_id": "evt-5",
                "at": "2026-01-05T00:00:00Z",
                "kind": "context.bound",
                "summary": "SessionStart context bound",
                "details": {},
            },
        ]
        (ledger_dir / "events.jsonl").write_text(
            "\n".join(json.dumps(row) for row in rows) + "\n{not-json\n",
            encoding="utf-8",
        )
        cls._ledger_bytes = (ledger_dir / "events.jsonl").read_bytes()
        cls._previous_root = cosmos_studio_app.PROJECT_ROOT
        cls.server = run_studio_server(port=0, project_root=cls.root)
        cls.port = int(cls.server.server_address[1])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cosmos_studio_app.PROJECT_ROOT = cls._previous_root
        cls._tmp.cleanup()

    def _get_json(self, path: str) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        try:
            with urllib.request.urlopen(url, timeout=30) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _get_text(self, path: str) -> tuple[int, str]:
        url = f"http://127.0.0.1:{self.port}{path}"
        try:
            with urllib.request.urlopen(url, timeout=30) as res:
                return res.status, res.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def test_report_is_scrubbed_and_bounded(self) -> None:
        status, report = self._get_json("/api/cosmos/report")
        self.assertEqual(status, 200)
        self.assertEqual(report["schema"], "cosmos.receipt-report/1")
        self.assertEqual(report["totals"]["total"], 5)
        self.assertEqual(report["blocked_by_rule"], {"G-01": 1})
        self.assertEqual(report["skipped"]["total"], 1)
        self.assertLessEqual(len(report["recent_blocks"]), 10)

        status, bounded = self._get_json("/api/cosmos/report?limit=1")
        self.assertEqual(status, 200)
        self.assertLessEqual(len(bounded["recent_blocks"]), 1)
        self.assertLessEqual(len(bounded["contracts"]), 1)
        self.assertEqual(bounded["filters"]["limit"], 1)

        # The server scrubs e-mail addresses, home paths and token shapes
        # before the bytes leave the process.
        _, raw = self._get_text("/api/cosmos/report")
        for leaked in ("harvey@example.com", "Harvey", "sk-abcdefghijklmnopqrstuvwxyz"):
            self.assertNotIn(leaked, raw)

    def test_report_honours_filters_and_rejects_a_bad_window(self) -> None:
        status, report = self._get_json("/api/cosmos/report?harness=opencode")
        self.assertEqual(status, 200)
        self.assertEqual(report["totals"]["total"], 1)
        self.assertEqual(report["by_harness_model"][0]["harness"], "opencode")

        status, bad = self._get_json("/api/cosmos/report?since=fortnight")
        self.assertEqual(status, 400)
        self.assertIn("since", bad["error"])

    def test_receipts_are_newest_first_scrubbed_and_counted(self) -> None:
        status, payload = self._get_json("/api/cosmos/receipts")
        self.assertEqual(status, 200)
        self.assertEqual(payload["schema"], "cosmos.receipts-view/1")
        self.assertEqual(payload["total"], 5)
        self.assertEqual(payload["returned"], 5)
        self.assertEqual(payload["skipped_unreadable"], 1)
        kinds = [row["kind"] for row in payload["receipts"]]
        self.assertEqual(kinds[0], "context.bound")
        self.assertEqual(kinds[-1], "contract.created")

        _, raw = self._get_text("/api/cosmos/receipts")
        for leaked in ("harvey@example.com", "Harvey", "sk-abcdefghijklmnopqrstuvwxyz"):
            self.assertNotIn(leaked, raw)

    def test_receipts_filter_by_kind_rule_and_query(self) -> None:
        status, blocked = self._get_json("/api/cosmos/receipts?kind=guard.blocked")
        self.assertEqual(status, 200)
        self.assertEqual(blocked["total"], 1)
        self.assertEqual(blocked["receipts"][0]["kind"], "guard.blocked")

        status, rule = self._get_json("/api/cosmos/receipts?rule_id=G-02")
        self.assertEqual(status, 200)
        self.assertEqual(rule["total"], 1)
        self.assertEqual(rule["receipts"][0]["kind"], "guard.detected")

        status, found = self._get_json("/api/cosmos/receipts?q=outside")
        self.assertEqual(status, 200)
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["receipts"][0]["kind"], "guard.blocked")

        status, missing = self._get_json("/api/cosmos/receipts?q=nothing-matches")
        self.assertEqual(status, 200)
        self.assertEqual(missing["total"], 0)
        self.assertEqual(missing["receipts"], [])

    def test_receipts_limit_defaults_and_caps(self) -> None:
        status, limited = self._get_json("/api/cosmos/receipts?limit=2")
        self.assertEqual(status, 200)
        self.assertEqual(limited["returned"], 2)
        self.assertEqual(limited["total"], 5)

        status, capped = self._get_json("/api/cosmos/receipts?limit=9999")
        self.assertEqual(status, 200)
        self.assertEqual(capped["filters"]["limit"], 200)
        self.assertEqual(capped["returned"], 5)

        status, defaulted = self._get_json("/api/cosmos/receipts?limit=0")
        self.assertEqual(status, 200)
        self.assertEqual(defaulted["filters"]["limit"], 50)

    def test_model_stats_scores_each_attribution_row(self) -> None:
        status, stats = self._get_json("/api/cosmos/model-stats")
        self.assertEqual(status, 200)
        self.assertEqual(stats["schema"], "cosmos.model-stats/1")
        self.assertEqual(len(stats["rows"]), 3)
        claude = next(row for row in stats["rows"] if row["harness"] == "claude-code")
        self.assertEqual(claude["events"], 3)
        self.assertEqual(claude["guard_blocked"], 1)
        self.assertEqual(claude["verifications_passed"], 1)
        self.assertEqual(claude["top_blocked_rules"], [{"rule": "G-01", "count": 1}])
        self.assertIn("pre-attribution", stats["coverage_note"])

        status, attributed = self._get_json(
            "/api/cosmos/model-stats?include_unattributed=0")
        self.assertEqual(status, 200)
        self.assertEqual(len(attributed["rows"]), 2)
        self.assertNotIn(
            ("unattributed", "unattributed"),
            {(row["harness"], row["model"]) for row in attributed["rows"]},
        )

    def test_endpoints_never_mutate_the_ledger(self) -> None:
        for path in ("/api/cosmos/report", "/api/cosmos/receipts",
                     "/api/cosmos/model-stats"):
            self.assertEqual(self._get_json(path)[0], 200)
        self.assertEqual(
            (self.root / ".cosmos" / "ledger" / "events.jsonl").read_bytes(),
            self._ledger_bytes,
        )
