"""LC1.20 — universal session / per-turn / subagent / lifecycle binding.

Four independent claims are proven here, each against a temp fixture repo
(never against the primary checkout):

1. **Universal binding contract.** ``tools.cosmos_session_start.bind`` /
   ``binding_envelope`` project one adapter-neutral envelope carrying exactly
   the normative field names every adapter family consumes
   (``BINDING_ENVELOPE_FIELDS``), read-only and never raising.
2. **Subagent World-binding is automatic (BIND-3).** The ``SubagentStart``
   hook is wired in committed ``.claude/settings.json`` and injects the binding
   into *any* spawned subagent before its first prompt — so binding does not
   depend on the parent choosing a special agent type — and records a durable
   ``subagent_bind`` event; the agent-type surface
   (``.claude/agents/cosmos.md``) still binds harnesses without that hook.
3. **Per-turn continuity stays live.** The UserPromptSubmit anchor still
   renders on every turn, cheaply (no obligation sync, no event-log writes).
4. **Lifecycle claims match live behavior.** ``.claude/hooks/lifecycle.sh`` and
   ``tools/cosmos_session_lifecycle.py`` no longer advertise "detect only", and
   the Stop path is proven to *block* end to end in block mode (and to stay
   record-only on SessionEnd, which has no decision control).
"""
from __future__ import annotations

import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_session_lifecycle as lifecycle
from tools import cosmos_session_start as session

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True, timeout=60).stdout.strip()


class _Fixture(unittest.TestCase):
    """Temp git repo with a Cosmos manifest, a declared task and a dirty option."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-binding-c3-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        _git(self.root, "init", "-q")
        self.write("cosmos.environment.json",
                   json.dumps({"environment_id": "cosmos:environment:developer:sample"}))
        self.write("docs/TRACKER.md",
                   "# Tracker\n\n<!-- cosmos:current-task: W2.01 Build the binding contract -->\n"
                   "- [ ] W2.01 Build the binding contract\n")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "init\n\nPlan: docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md\n"
                                            "Work-Unit: LC1.20")

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


# --------------------------------------------------------------------------------------
# 1. The universal binding envelope (the seam every adapter family consumes)
# --------------------------------------------------------------------------------------


class BindingEnvelopeContractTests(_Fixture):
    def test_envelope_carries_every_normative_field(self) -> None:
        envelope = session.binding_envelope(self.root, adapter_id="cursor")
        missing = [field for field in session.BINDING_ENVELOPE_FIELDS if field not in envelope]
        self.assertEqual(missing, [], f"adapters depend on these exact field names: {missing}")
        self.assertEqual(envelope["schema"], session.BINDING_ENVELOPE_SCHEMA)
        self.assertEqual(envelope["adapter_id"], "cursor")
        self.assertIsInstance(envelope["errors"], list)

    def test_bind_projects_envelope_and_rendered_text_for_the_adapter(self) -> None:
        projection = session.bind("opencode", self.root)
        self.assertEqual(projection["adapter_id"], "opencode")
        self.assertEqual(projection["schema"], session.BINDING_ENVELOPE_SCHEMA)
        self.assertEqual(projection["generated_at"], projection["envelope"]["generated_at"])
        text = projection["text"]
        self.assertIn("== Cosmos binding", text)
        self.assertIn("cosmos:environment:developer:sample", text)
        self.assertIn("W2.01 Build the binding contract", text)
        self.assertIn("cosmos_bind_context", text)  # the rebind route the agent is told to use

    def test_workspace_head_branch_and_dirty_are_real_git_facts(self) -> None:
        envelope = session.binding_envelope(self.root, adapter_id="a")
        self.assertEqual(envelope["head_sha"], _git(self.root, "rev-parse", "HEAD"))
        self.assertEqual(envelope["branch"], _git(self.root, "rev-parse", "--abbrev-ref", "HEAD"))
        self.assertFalse(envelope["dirty"])
        self.write("wip.txt", "unfinished\n")
        envelope = session.binding_envelope(self.root, adapter_id="a")
        self.assertTrue(envelope["dirty"])
        self.assertEqual(envelope["workspace"]["uncommitted"], 1)

    def test_work_unit_and_active_plan_come_from_durable_state(self) -> None:
        envelope = session.binding_envelope(self.root, adapter_id="a")
        self.assertEqual(envelope["work_unit"], "LC1.20")
        # No attested authority in the fixture: HEAD's `Plan:` trailer is the fallback.
        self.assertEqual(envelope["active_plan"],
                         "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md")
        self.assertEqual(session.work_unit_facts(self.root)["source"], "HEAD trailer")

    def test_attested_authority_overrides_the_head_trailer_for_active_plan(self) -> None:
        plan = "docs/plans/GOVERNED-PLAN.md"
        self.write("docs/plans/GOVERNED-PLAN.md", "# Governed plan\n")
        self.write("governance/policy/scope-freeze.json", json.dumps({
            "schema": "cosmos.scope-freeze/1", "freeze": {"active": True},
            "programme_plans": [plan]}))
        self.write("governance/decisions/DEC-TEST-01.md",
                   f"# DEC\n\n**Status:** ATTESTED\n\nGoverning plan: {plan}\n")
        facts = session.active_plan_facts(self.root)
        self.assertEqual(facts["path"], plan)
        self.assertTrue(facts["established"])
        self.assertEqual(facts["source"], "attested-authority")
        self.assertEqual(session.binding_envelope(self.root)["active_plan"], plan)

    def test_projection_is_read_only_never_syncs_the_ledger(self) -> None:
        self.write("governance/obligations/sources.json", json.dumps({
            "schema": "cosmos.obligation-sources/1", "sources": [
                {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]}]}))
        from tools import cosmos_obligations as obl

        obl.sync(self.root)  # seed the ledger, then freeze it
        ledger = self.root / "governance" / "obligations" / "ledger.jsonl"
        before = ledger.read_bytes()
        events = self.root / ".cosmos" / "sessions" / "session-events.jsonl"
        self.assertFalse(events.is_file())
        session.bind("a", self.root)
        session.binding_envelope(self.root, adapter_id="b")
        self.assertEqual(ledger.read_bytes(), before, "bind() must never append to the obligation ledger")
        self.assertFalse(events.is_file(), "bind() must not attribute a session")

    def test_obligations_and_health_summaries_expose_state_not_prose(self) -> None:
        self.write("governance/obligations/sources.json", json.dumps({
            "schema": "cosmos.obligation-sources/1", "sources": [
                {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]}]}))
        from tools import cosmos_obligations as obl

        obl.sync(self.root)
        summary = session.binding_envelope(self.root)["obligations_summary"]
        self.assertTrue(summary["available"])
        self.assertIn("unresolved", summary)
        self.assertIn("by_state", summary)
        self.assertTrue(summary["ledger_in_sync"])
        health = session.binding_envelope(self.root)["health_summary"]
        self.assertFalse(health["available"])  # no register snapshot in a fixture — reported, not invented

    def test_unreadable_sections_degrade_to_errors_never_exceptions(self) -> None:
        bare = Path(tempfile.mkdtemp(prefix="cosmos-binding-bare-"))
        self.addCleanup(shutil.rmtree, bare, ignore_errors=True)  # not a git repo, no manifest
        envelope = session.binding_envelope(bare, adapter_id="a")
        self.assertEqual([f for f in session.BINDING_ENVELOPE_FIELDS if f not in envelope], [])
        self.assertIsNone(envelope["head_sha"])
        self.assertIsNone(envelope["dirty"])
        self.assertIsNone(envelope["world_id"])
        self.assertTrue(envelope["errors"], "failed sections must be reported")
        self.assertIn("== Cosmos binding", session.render_envelope(envelope))

    def test_freshness_contract_drives_reprojection(self) -> None:
        envelope = session.binding_envelope(self.root)
        freshness = envelope["freshness"]
        self.assertEqual(freshness["ttl_seconds"], session.BINDING_ENVELOPE_TTL_SECONDS)
        self.assertEqual(freshness["generated_at"], envelope["generated_at"])
        self.assertIsInstance(freshness["reasons"], list)
        self.assertTrue(freshness["stale"], "no World graph / health snapshot in a fixture is stale")
        self.assertIn("health_snapshot_missing", freshness["reasons"])
        self.assertIn("world_graph_stale_vs_head", freshness["reasons"])

    def test_bind_cli_is_reachable_by_adapters_that_shell_out(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "tools" / "cosmos_session_start.py"),
             "bind", "--root", str(self.root), "--adapter", "cli"],
            capture_output=True, text=True, timeout=120, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])
        projection = json.loads(proc.stdout)
        self.assertEqual(projection["adapter_id"], "cli")
        self.assertEqual([f for f in session.BINDING_ENVELOPE_FIELDS if f not in projection["envelope"]], [])


# --------------------------------------------------------------------------------------
# 2. Subagent World-binding is automatic (BIND-3)
# --------------------------------------------------------------------------------------


class SubagentBindingTests(_Fixture):
    def payload(self, agent_type: str = "cosmos") -> str:
        return json.dumps({"session_id": "s-sub", "agent_id": "agent-1", "agent_type": agent_type})

    def hook_env(self, extra_path: str | None = None) -> dict:
        """Environment for running a committed hook script against the fixture.

        The scripts resolve ``$CLAUDE_PROJECT_DIR/tools/…`` exactly as Claude
        Code does in production, so the fixture gets its own ``tools/`` tree
        (the primary checkout is never exercised by these tests).
        """
        if not (self.root / "tools").is_dir():
            shutil.copytree(REPO_ROOT / "tools", self.root / "tools",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        path = os.environ.get("PATH", "")
        if extra_path:
            path = f"{extra_path}{os.pathsep}{path}"
        return {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root), "PATH": path}

    def test_every_agent_type_gets_the_binding_injected_first(self) -> None:
        for agent_type in ("cosmos", "general-purpose", "Explore", "Plan"):
            with self.subTest(agent_type=agent_type):
                out = json.loads(session.handle_subagent_hook(self.root, self.payload(agent_type)))
                hook = out["hookSpecificOutput"]
                self.assertEqual(hook["hookEventName"], "SubagentStart")
                context = hook["additionalContext"]
                self.assertIn("== Cosmos binding", context)
                self.assertIn("spawned as a subagent", context)
                self.assertIn("W2.01 Build the binding contract", context)
                self.assertNotIn("UNAVAILABLE", context)

    def test_injected_binding_carries_the_live_envelope_facts(self) -> None:
        out = json.loads(session.handle_subagent_hook(self.root, self.payload()))
        context = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("cosmos:environment:developer:sample", context)
        self.assertIn(_git(self.root, "rev-parse", "HEAD")[:12], context)
        self.assertIn("branch", context.lower())

    def test_each_injection_is_recorded_as_durable_evidence(self) -> None:
        session.handle_subagent_hook(self.root, self.payload("Explore"))
        events = [json.loads(line) for line in
                  (self.root / ".cosmos" / "sessions" / "session-events.jsonl")
                  .read_text(encoding="utf-8").splitlines() if line.strip()]
        recorded = [e for e in events if e.get("event") == session.SUBAGENT_EVENT]
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["agent_type"], "Explore")
        self.assertEqual(recorded[0]["head"], _git(self.root, "rev-parse", "HEAD"))
        self.assertEqual(recorded[0]["harness"], "claude-code")

    def test_garbage_input_still_injects_or_fails_visibly_but_never_raises(self) -> None:
        for raw in ("not json at all", "", json.dumps(["a", "b"])):
            with self.subTest(raw=raw[:12]):
                out = json.loads(session.handle_subagent_hook(self.root, raw))
                self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SubagentStart")
                self.assertTrue(out["hookSpecificOutput"]["additionalContext"])

    def test_committed_settings_wire_subagent_start_to_the_hook_script(self) -> None:
        settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        groups = settings["hooks"].get("SubagentStart")
        self.assertTrue(groups, "SubagentStart is not wired — subagents would start blind")
        commands = [h.get("command", "") for g in groups for h in g.get("hooks", [])]
        self.assertTrue(any("subagent-start.sh" in c for c in commands), commands)
        script = REPO_ROOT / ".claude" / "hooks" / "subagent-start.sh"
        self.assertTrue(script.is_file())
        body = script.read_text(encoding="utf-8")
        self.assertIn("subagent-bind", body)
        self.assertIn("cosmos_session_start.py", body)
        # No matcher: the injection must cover every agent type, not one name.
        self.assertTrue(all("matcher" not in g for g in groups))

    def test_existing_hook_coverage_survives_the_subagent_addition(self) -> None:
        settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        hooks = settings["hooks"]
        for event, needle in (("SessionStart", "session-start.sh"),
                              ("UserPromptSubmit", "user-prompt-submit.sh"),
                              ("Stop", "lifecycle.sh Stop"),
                              ("SessionEnd", "lifecycle.sh SessionEnd")):
            with self.subTest(event=event):
                commands = [h.get("command", "") for g in hooks.get(event, []) for h in g.get("hooks", [])]
                self.assertTrue(any(needle in c for c in commands), f"{event} wiring lost: {commands}")

    def test_agent_type_surface_still_binds_harnesses_without_the_hook(self) -> None:
        agent = (REPO_ROOT / ".claude" / "agents" / "cosmos.md").read_text(encoding="utf-8")
        self.assertIn("name: cosmos", agent)
        lowered = agent.lower()
        self.assertIn("bind", lowered)
        # Same predicate as the capability-health probe, so the register agrees.
        self.assertTrue("cosmos.py brief" in lowered or "cosmos_bind_context" in lowered)
        self.assertNotIn("python tools/cosmos.py brief", agent,
                         "the documented `cosmos.py brief` subcommand does not exist — "
                         "the agent surface must not send agents to a dead command")
        self.assertIn("MANDATORY FIRST ACTION", agent)

        # The C2 probe must still rate the real surface WORKING.
        from tools import cosmos_capability_health as H

        cap = H.probe_subagent_binding(REPO_ROOT)
        self.assertEqual(cap.id, "subagent-binding")
        self.assertEqual(cap.status, H.WORKING, cap.detail)

    @unittest.skipUnless(shutil.which("sh"), "no POSIX shell to execute the hook script")
    def test_subagent_start_script_end_to_end(self) -> None:
        script = REPO_ROOT / ".claude" / "hooks" / "subagent-start.sh"
        proc = subprocess.run(["sh", str(script)], input=self.payload("general-purpose"),
                              capture_output=True, text=True, env=self.hook_env(), timeout=120,
                              encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])
        out = json.loads(proc.stdout)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SubagentStart")
        self.assertIn("Cosmos binding", out["hookSpecificOutput"]["additionalContext"])
        # the durable evidence the injection happened
        events = (self.root / ".cosmos" / "sessions" / "session-events.jsonl").read_text(encoding="utf-8")
        self.assertIn(session.SUBAGENT_EVENT, events)

    @unittest.skipUnless(shutil.which("sh"), "no POSIX shell to execute the hook script")
    def test_per_turn_continuity_script_end_to_end(self) -> None:
        script = REPO_ROOT / ".claude" / "hooks" / "user-prompt-submit.sh"
        proc = subprocess.run(["sh", str(script)], input=json.dumps({"session_id": "s-1"}),
                              capture_output=True, text=True, env=self.hook_env(), timeout=120,
                              encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])
        out = json.loads(proc.stdout)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("== Cosmos continuity", out["hookSpecificOutput"]["additionalContext"])

    def test_every_hook_verifies_the_interpreter_actually_runs(self) -> None:
        """The Windows `python3` App Execution Alias is a stub (exit 49).

        Presence in PATH is not proof of execution: a hook that trusts it dies
        silently and the session starts blind. Every committed hook must probe
        the interpreter and record a durable failure when none runs.
        """
        hooks = sorted((REPO_ROOT / ".claude" / "hooks").glob("*.sh"))
        self.assertGreaterEqual(len(hooks), 4)
        for script in hooks:
            body = script.read_text(encoding="utf-8")
            with self.subTest(script=script.name):
                self.assertIn('-c "pass"', body, "interpreter must be proven to execute")
                self.assertIn("hook-interpreter-failures.log", body,
                              "a hook that cannot run python must record why, not vanish")

    @unittest.skipUnless(shutil.which("sh"), "no POSIX shell to execute the hook script")
    def test_hook_skips_a_stub_python3_and_still_binds(self) -> None:
        stub_dir = Path(tempfile.mkdtemp(prefix="c3-stub-python-"))
        self.addCleanup(shutil.rmtree, stub_dir, ignore_errors=True)
        stub = stub_dir / "python3"
        stub.write_text("#!/bin/sh\necho 'Python was not found' >&2\nexit 49\n", encoding="utf-8")
        try:
            stub.chmod(0o755)
        except OSError:  # pragma: no cover - Windows without POSIX modes
            pass
        script = REPO_ROOT / ".claude" / "hooks" / "subagent-start.sh"
        proc = subprocess.run(["sh", str(script)], input=self.payload(),
                              capture_output=True, text=True,
                              env=self.hook_env(extra_path=str(stub_dir)), timeout=120, encoding="utf-8")
        self.assertEqual(proc.returncode, 0,
                         f"stub python3 was not skipped: rc={proc.returncode} {proc.stderr[:1000]}")
        out = json.loads(proc.stdout)
        self.assertIn("Cosmos binding", out["hookSpecificOutput"]["additionalContext"])


# --------------------------------------------------------------------------------------
# 3. Per-turn continuity stays live (regression guard while LC1.20 adds surfaces)
# --------------------------------------------------------------------------------------


class PerTurnContinuityTests(_Fixture):
    def test_anchor_is_still_injected_on_every_prompt(self) -> None:
        out = json.loads(session.handle_continuity_hook(self.root, json.dumps({"session_id": "s-1"})))
        hook = out["hookSpecificOutput"]
        self.assertEqual(hook["hookEventName"], "UserPromptSubmit")
        self.assertIn("== Cosmos continuity", hook["additionalContext"])
        self.assertIn("W2.01 Build the binding contract", hook["additionalContext"])

    def test_anchor_stays_cheap_no_sync_no_session_attribution(self) -> None:
        self.write("governance/obligations/sources.json", json.dumps({
            "schema": "cosmos.obligation-sources/1", "sources": [
                {"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]}]}))
        from tools import cosmos_obligations as obl

        obl.sync(self.root)
        ledger = self.root / "governance" / "obligations" / "ledger.jsonl"
        before = ledger.read_bytes()
        session.handle_continuity_hook(self.root, json.dumps({"session_id": "s-1"}))
        self.assertEqual(ledger.read_bytes(), before, "the per-turn anchor must not sync the ledger")
        self.assertFalse((self.root / ".cosmos" / "sessions" / "session-events.jsonl").is_file())

    def test_anchor_reports_change_since_the_previous_turn(self) -> None:
        _first, state = session.continuity_anchor(self.root)
        self.write("wip.txt", "new work\n")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "advance\n\nPlan: docs/plans/x.md\nWork-Unit: LC1.20")
        text, _ = session.continuity_anchor(self.root, previous=state)
        self.assertIn("Changed since your last turn", text)
        self.assertIn("HEAD moved", text)


# --------------------------------------------------------------------------------------
# 4. Lifecycle claims match live blocking/remediation behaviour
# --------------------------------------------------------------------------------------


class LifecycleClaimTests(_Fixture):
    def setUp(self) -> None:
        super().setUp()
        from tools import cosmos_decisions as decisions

        policy = REPO_ROOT / decisions.POLICY_RELATIVE
        if policy.is_file():
            target = self.root / decisions.POLICY_RELATIVE
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(policy, target)
        self.transcript = self.root / "transcript.jsonl"

    def say(self, assistant: str | None = None, operator: str | None = None) -> None:
        with open(self.transcript, "a", encoding="utf-8") as handle:
            if operator is not None:
                handle.write(json.dumps({"type": "user", "message": {"role": "user", "content": operator}}) + "\n")
            if assistant is not None:
                handle.write(json.dumps({"type": "assistant",
                                         "message": {"content": [{"type": "text", "text": assistant}]}}) + "\n")

    def test_stale_detect_only_claims_are_gone(self) -> None:
        script = (REPO_ROOT / ".claude" / "hooks" / "lifecycle.sh").read_text(encoding="utf-8")
        self.assertNotIn("Detect mode only", script)
        self.assertNotIn("never blocks the session", script,
                         "lifecycle.sh still advertises a claim the Stop hook contradicts")
        self.assertIn("BLOCKING IS LIVE HERE", script)
        module_doc = lifecycle.__doc__ or ""
        self.assertNotIn("Nothing here blocks a session", module_doc)
        self.assertNotIn("Detect mode.", module_doc)
        self.assertIn("BLOCKS", module_doc)

    def test_stop_path_really_blocks_through_the_commissioned_hook_chain(self) -> None:
        # The chain as Claude Code runs it: settings.json Stop -> lifecycle.sh ->
        # tools/cosmos_session_lifecycle.py hook Stop -> cosmos_continuation.
        from tools import cosmos_continuation as continuation

        self.assertEqual(continuation.policy_mode(self.root), "block")
        self.say(operator="continue", assistant="LC1.20 envelope is implemented.")
        output = lifecycle.handle_hook(
            self.root, "Stop", json.dumps({"session_id": "s-1", "stop_hook_active": False,
                                           "transcript_path": str(self.transcript)}))
        self.assertTrue(output, "block mode must refuse this stop")
        decision = json.loads(output)
        self.assertEqual(decision["decision"], "block")
        self.assertIn("Do not stop", decision["reason"])
        self.assertIn("W2.01 Build the binding contract", decision["reason"])
        # …and the heartbeat was still recorded, so blocking never hides state.
        self.assertEqual(lifecycle.read_events(self.root)[-1]["event"], "turn_end")

    def test_detect_mode_still_merely_records(self) -> None:
        from tools import cosmos_decisions as decisions

        policy_path = self.root / decisions.POLICY_RELATIVE
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
        policy.setdefault("continuation", {})["mode"] = "detect"
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        self.say(operator="continue", assistant="working")
        output = lifecycle.handle_hook(
            self.root, "Stop", json.dumps({"session_id": "s-1", "stop_hook_active": False,
                                           "transcript_path": str(self.transcript)}))
        self.assertEqual(output, "")

    def test_session_end_records_and_preserves_without_claiming_to_block(self) -> None:
        self.write("wip.txt", "unfinished\n")
        output = lifecycle.handle_hook(
            self.root, "SessionEnd", json.dumps({"session_id": "s-1", "reason": "prompt_input_exit"}))
        self.assertEqual(output, "", "SessionEnd has no decision control in Claude Code")
        event = lifecycle.read_events(self.root)[-1]
        self.assertEqual(event["event"], "session_end")
        self.assertGreaterEqual(event["uncommitted"], 1)  # wip.txt + the copied policy file
        self.assertIn("checkpoint", event, "uncommitted work must be preserved or report why not")


class SessionStartCapabilityRefreshTests(_Fixture):
    """L5 clause: the register refreshes at SessionStart (EXECUTION-PROTOCOL §19)."""

    def write_snapshot(self, capabilities: list[dict], attention: list[str]) -> None:
        path = self.root / ".cosmos" / "health" / "last.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "generated_at": "2026-09-27T00:00:00Z",
            "head": _git(self.root, "rev-parse", "HEAD").strip()[:12],
            "summary": {"WORKING": 1, "DEGRADED": len(capabilities) - len(attention),
                        "NOT_CONNECTED": len(attention), "DISABLED": 0, "ERROR": 0, "UNKNOWN": 0},
            "attention": attention,
            "capabilities": capabilities,
        }), encoding="utf-8")

    def test_degraded_ids_surface_next_to_the_attention_list(self) -> None:
        self.write_snapshot(
            [{"id": "semantic-retrieval", "status": "DEGRADED"},
             {"id": "watcher", "status": "NOT_CONNECTED"}],
            attention=["watcher"])
        facts = session.capability_facts(self.root)
        self.assertEqual(facts["attention"], ["watcher"])
        self.assertEqual(facts["degraded"], ["semantic-retrieval"])

        rendered = session.render(session.collect(self.root))
        self.assertIn("Needs attention: watcher", rendered)
        self.assertIn("Degraded (up but impaired): semantic-retrieval", rendered,
                      "a working-but-impaired capability must be visible in the binding")

        envelope = session.binding_envelope(self.root)["health_summary"]
        self.assertEqual(envelope["degraded"], ["semantic-retrieval"])

    def test_session_start_spawns_the_detached_capability_refresh(self) -> None:
        captured: list[list[str]] = []

        def capture(argv, log_handle, root, flags):  # noqa: ANN001
            captured.append(list(argv))

        # The flag is C2's LC1.18 surface and may not be merged into this build
        # yet; the call site's shape is what this worker owns, so pin it here.
        with mock.patch.object(session, "_supports_async_refresh", lambda p: True), \
                mock.patch.object(session, "_spawn_detached", capture), \
                mock.patch.object(session, "start_background_refresh", lambda r: "skipped (test)"):
            out = json.loads(session.handle_hook(
                self.root, json.dumps({"session_id": "s-1", "source": "startup"}), refresh=True))
        self.assertTrue(out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(len(captured), 1, "exactly one detached refresh, never stacked")
        argv = captured[0]
        self.assertIn("--refresh-async", argv)
        self.assertEqual(argv[argv.index("--trigger") + 1], session.CAPABILITY_REFRESH_TRIGGER)
        self.assertEqual(argv[argv.index("--root") + 1], str(self.root))
        events = lifecycle.read_events(self.root)
        self.assertEqual(events[-1]["capability_refresh"], "refresh spawned (trigger session-start)")

    def test_status_always_agrees_with_what_this_build_can_do(self) -> None:
        """Today (flag absent): skipped. After LC1.18 merges: spawned. Never a lie."""
        captured: list[list[str]] = []
        script = Path(session.__file__).resolve().parent / session.CAPABILITY_HEALTH_TOOL
        supported = session._supports_async_refresh(script)
        with mock.patch.object(session, "_spawn_detached",
                               lambda *a, **k: captured.append(list(a[0]))):
            status = session.start_capability_refresh(self.root)
        if supported:
            self.assertEqual(status, "refresh spawned (trigger session-start)")
            self.assertEqual(len(captured), 1)
        else:
            self.assertTrue(status.startswith("skipped:"), status)
            self.assertEqual(captured, [], "no child may be spawned when the flag is absent")

    def test_refresh_skips_cleanly_when_the_flag_has_not_landed(self) -> None:
        with mock.patch.object(session, "_supports_async_refresh", lambda p: False), \
                mock.patch.object(session, "_spawn_detached", lambda *a, **k: self.fail("must not spawn")):
            status = session.start_capability_refresh(self.root)
        self.assertTrue(status.startswith("skipped:"), status)

    def test_a_failing_refresh_never_blocks_the_session(self) -> None:
        def boom(*_args, **_kwargs):
            raise OSError("no spawning today")

        with mock.patch.object(session, "_supports_async_refresh", lambda p: True), \
                mock.patch.object(session, "_spawn_detached", boom), \
                mock.patch.object(session, "start_background_refresh", lambda r: "skipped (test)"):
            out = json.loads(session.handle_hook(
                self.root, json.dumps({"session_id": "s-1", "source": "startup"}), refresh=True))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertTrue(out["hookSpecificOutput"]["additionalContext"])
        event = lifecycle.read_events(self.root)[-1]
        # Either layer reports the failure — what matters is that it is reported
        # in the session event and the hook still returned a valid binding.
        self.assertTrue(event["capability_refresh"].startswith(
            ("spawn failed", "capability refresh failed to start")), event["capability_refresh"])

    def test_call_site_uses_the_same_cli_as_the_proven_post_commit_trigger(self) -> None:
        # The flag is C2's LC1.18 surface; the call site must not invent a shape.
        source = (REPO_ROOT / "tools" / "cosmos_session_start.py").read_text(encoding="utf-8")
        self.assertIn('"--refresh-async"', source)
        self.assertIn('CAPABILITY_REFRESH_TRIGGER = "session-start"', source)
        self.assertIn('"--trigger", CAPABILITY_REFRESH_TRIGGER', source)
        self.assertNotIn("import tools.cosmos_capability_health", source,
                         "the health tool is spawned, never imported (probes must stay out-of-band)")


class OpenCodeWiringTests(_Fixture):
    """The harness this checkout actually runs (OpenCode) must bind too."""

    PLUGIN = REPO_ROOT / "tools" / "cosmos_opencode_push.js"

    def hook_env(self) -> dict:
        if not (self.root / "tools").is_dir():
            shutil.copytree(REPO_ROOT / "tools", self.root / "tools",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        return {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}

    def test_plugin_is_the_global_push_plugin_and_uses_the_context_hook(self) -> None:
        self.assertTrue(self.PLUGIN.is_file())
        body = self.PLUGIN.read_text(encoding="utf-8")
        # Observed live: importing @opencode/plugin makes OpenCode log "failed to load plugin" and skip the file.
        for line in body.splitlines():
            if line.startswith("import "):
                self.assertNotIn("@opencode/plugin", line)
                self.assertNotIn(" from \"@", line)  # no npm packages: Node built-ins only
        self.assertIn('id: "cosmos-push"', body)
        self.assertIn('ctx.session.hook("context"', body)
        self.assertIn("/cosmos-watchdog/event", body)  # the same daemon as the Claude Code hook
        self.assertIn("event.system.push", body)

    def test_plugin_placeholders_are_filled_by_setup(self) -> None:
        body = self.PLUGIN.read_text(encoding="utf-8")
        self.assertIn("__PYTHON__", body)
        self.assertIn("__PORT__", body)

    @unittest.skipUnless(shutil.which("node"), "no node runtime")
    def test_plugin_syntax_is_valid(self) -> None:
        proc = subprocess.run(["node", "--experimental-strip-types", "--check", str(self.PLUGIN)],
                              capture_output=True, text=True, timeout=120, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])


class PreToolUseGuardWiringTests(_Fixture):
    """LC1.19 wiring on the LC1.20-owned surface: the guard runs on every tool call.

    The gate entry (``python -m runtime.cosmos_runtime.governance.gates hook
    PreToolUse``, C4a's LC1.19 handoff) decides allow/deny from stdin JSON and
    always exits 0. This worker owns only the config + dispatch wrapper.
    """

    WRAPPER = REPO_ROOT / ".claude" / "hooks" / "pre-tool-use.sh"
    GATE_CLI = "-m runtime.cosmos_runtime.governance.gates hook PreToolUse"

    def bare_env(self) -> dict:
        return {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}

    def test_settings_wire_pretooluse_to_the_guard_wrapper(self) -> None:
        settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        groups = settings["hooks"].get("PreToolUse")
        self.assertTrue(groups, "PreToolUse is not wired — L3/L8 stay prompt-only on this path")
        commands = [h.get("command", "") for g in groups for h in g.get("hooks", [])]
        self.assertTrue(any("pre-tool-use.sh" in c for c in commands), commands)
        # No matcher: the Effect Broker must see every tool call, not one name.
        self.assertTrue(all("matcher" not in g for g in groups), groups)
        # …and the pre-existing hook coverage survives the addition.
        for event in ("SessionStart", "UserPromptSubmit", "SubagentStart", "Stop", "SessionEnd"):
            self.assertIn(event, settings["hooks"], f"{event} wiring lost")

    def test_wrapper_dispatches_the_exact_documented_gate_cli(self) -> None:
        body = self.WRAPPER.read_text(encoding="utf-8")
        self.assertIn(self.GATE_CLI, body)
        self.assertIn("INPUT=$(cat)", body, "stdin must be forwarded to the gate")
        self.assertIn('case "$OUT" in', body, "the decision JSON must be passed through untouched")
        self.assertIn("'{\"hookSpecificOutput\": %s}", body,
                      "an unwrapped decision would be silently ignored by the harness")
        self.assertIn("pre-tool-use-guard.status", body,
                      "a gate that cannot run must be visible on disk, never silent")

    @unittest.skipUnless(shutil.which("sh"), "no POSIX shell to execute the hook script")
    def test_wrapper_passes_a_real_gate_decision_through(self) -> None:
        # Stand-in for C4a's entry with the identical CLI contract; the real
        # module lands with LC1.19 and this wrapper does not change.
        self.write("runtime/cosmos_runtime/governance/gates.py",
                   "import json, sys\n"
                   "def hook_main(argv=None):\n"
                   "    json.load(sys.stdin)\n"
                   "    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse',"
                   " 'permissionDecision': 'deny', 'permissionDecisionReason': 'fixture gate'}}))\n"
                   "    return 0\n"
                   "if __name__ == '__main__':\n"
                   "    raise SystemExit(hook_main())\n")
        payload = json.dumps({"tool_name": "AskUserQuestion", "tool_input": {"question": "which branch?"}})
        proc = subprocess.run(["sh", str(self.WRAPPER)], input=payload, capture_output=True,
                              text=True, env=self.bare_env(), timeout=120, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])
        decision = json.loads(proc.stdout)
        self.assertEqual(decision["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse((self.root / ".cosmos" / "sessions" / "pre-tool-use-guard.status").exists())

    @unittest.skipUnless(shutil.which("sh"), "no POSIX shell to execute the hook script")
    def test_wrapper_never_blocks_the_harness_when_the_gate_entry_is_absent(self) -> None:
        # No runtime/ package here (LC1.19 not merged into this build): the
        # wrapper must stay silent AND record why — fail-open on a missing
        # guard, never a hostage-taking deny-all.
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}})
        proc = subprocess.run(["sh", str(self.WRAPPER)], input=payload, capture_output=True,
                              text=True, env=self.bare_env(), timeout=120, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])
        self.assertEqual(proc.stdout.strip(), "")
        status = (self.root / ".cosmos" / "sessions" / "pre-tool-use-guard.status").read_text(encoding="utf-8")
        self.assertIn("gate entry produced no decision", status)


    @unittest.skipUnless(shutil.which("sh"), "no POSIX shell to execute the hook script")
    def test_wrapper_runs_the_real_gate_entry_and_denies_a_resolvable_question(self) -> None:
        """End-to-end proof of L3/L8 on the Claude Code path (LC1.19 entry present)."""
        gates = REPO_ROOT / "runtime" / "cosmos_runtime" / "governance" / "gates.py"
        if not gates.is_file() or "def hook_main" not in gates.read_text(encoding="utf-8"):
            self.skipTest("LC1.19 gate entry (hook_main) not present in this build")
        shutil.copytree(REPO_ROOT / "runtime" / "cosmos_runtime",
                        self.root / "runtime" / "cosmos_runtime",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        # runtime.cosmos_runtime.__init__ imports `tools.*`, which resolves from
        # the project root exactly as it does in a real checkout.
        shutil.copytree(REPO_ROOT / "tools", self.root / "tools",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        payload = json.dumps({"tool_name": "AskUserQuestion",
                              "tool_input": {"question": "which branch am I on?"}})
        proc = subprocess.run(["sh", str(self.WRAPPER)], input=payload, capture_output=True,
                              text=True, env=self.bare_env(), timeout=180, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])
        outer = json.loads(proc.stdout)
        decision = outer["hookSpecificOutput"]
        self.assertEqual(decision["hookEventName"], "PreToolUse")
        self.assertEqual(decision["permissionDecision"], "deny", decision)
        self.assertTrue(str(decision.get("permissionDecisionReason", "")).strip())
        self.assertIn("branch", decision["permissionDecisionReason"].lower(),
                      "the refusal must be evidence-sourced, not a bare deny")
        self.assertFalse((self.root / ".cosmos" / "sessions" / "pre-tool-use-guard.status").exists(),
                         "a working gate must not leave the 'no decision' status behind")


class SessionStartDaemonTriggerTests(_Fixture):
    """LC1.23 (C5b handoff): the watcher daemon install trigger lives in SessionStart."""

    def refresh_hook(self) -> dict:
        with mock.patch.object(session, "_spawn_detached", lambda *a, **k: None), \
                mock.patch.object(session, "start_background_refresh", lambda r: "skipped (test)"):
            return json.loads(session.handle_hook(
                self.root, json.dumps({"session_id": "s-1", "source": "startup"}), refresh=True))

    def test_trigger_is_wired_and_carries_no_second_test_guard(self) -> None:
        source = (REPO_ROOT / "tools" / "cosmos_session_start.py").read_text(encoding="utf-8")
        self.assertIn("from tools.cosmos_daemon_supervisor import ensure_installed_on_session_start", source)
        self.assertIn("ensure_installed_on_session_start(root)", source)
        self.assertIn("except Exception:", source, "the daemon trigger must never raise into SessionStart")
        self.assertNotIn("allow_in_test_process", source,
                         "the test guard belongs inside C5b's function, not at this call site")

    def test_symbol_present_calls_the_installer_with_the_project_root(self) -> None:
        calls: list = []
        fake = types.ModuleType("tools.cosmos_daemon_supervisor")

        def fake_ensure(root):
            calls.append(root)
            return {"status": "installed"}

        fake.ensure_installed_on_session_start = fake_ensure
        with mock.patch.dict(sys.modules, {"tools.cosmos_daemon_supervisor": fake}):
            out = self.refresh_hook()
        self.assertEqual(calls, [self.root])
        self.assertEqual(json.loads(lifecycle.read_events(self.root)[-1]["daemon_install"]), {"status": "installed"})
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_absent_symbol_is_recorded_and_never_breaks_the_binding(self) -> None:
        # LC1.20/LC1.23 merge integration: C5b's real symbol now exists on
        # launch, so the old tree-state assumption would exercise no absent
        # branch at all. Simulate the absence explicitly (module present but
        # attribute missing) — the binding must never break either way.
        fake = types.ModuleType("tools.cosmos_daemon_supervisor")
        with mock.patch.dict(sys.modules, {"tools.cosmos_daemon_supervisor": fake}):
            out = self.refresh_hook()
        self.assertTrue(out["hookSpecificOutput"]["additionalContext"])
        status = lifecycle.read_events(self.root)[-1]["daemon_install"]
        self.assertTrue(status.startswith(("symbol-absent", "error")), status)

    def test_installer_failure_is_recorded_not_raised(self) -> None:
        fake = types.ModuleType("tools.cosmos_daemon_supervisor")

        def boom(root):
            raise RuntimeError("watcher install exploded")

        fake.ensure_installed_on_session_start = boom
        with mock.patch.dict(sys.modules, {"tools.cosmos_daemon_supervisor": fake}):
            out = self.refresh_hook()
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        status = lifecycle.read_events(self.root)[-1]["daemon_install"]
        self.assertTrue(status.startswith("error:"), status)
        self.assertIn("watcher install exploded", status)


if __name__ == "__main__":
    unittest.main()
