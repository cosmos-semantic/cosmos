"""PV-C1: Cosmos Delta projection tests (cosmos.delta-report/1).

Contract: spec/delta/COSMOS-DELTA-CONTRACT.md.
CD-001 reconciliation (1-to-1 with durable sources), CD-002 read-only,
CD-003 no fabrication, plus actor-switch and model-dispatch attribution.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_studio_app
from tools.cosmos_delta import (
    DELTA_REPORT_SCHEMA,
    build_delta_report,
    compare_model_performance,
    load_effect_log,
    load_graph_knowledge,
    query_events,
    derive_sessions,
)


def _knowledge(lifecycle_state: str) -> dict:
    return {
        "schema": "cosmos.knowledge/1",
        "lifecycle_state": lifecycle_state,
        "display_name": "k",
        "statement": "s",
    }


class TestCosmosDeltaProjection(unittest.TestCase):
    def setUp(self) -> None:
        fd, self._log_path = tempfile.mkstemp(
            prefix="delta-fixture-", suffix=".jsonl")
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = self._log_path
        self._graph_path = self._log_path + ".graph.json"
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        for candidate in (self._log_path, self._graph_path):
            if os.path.exists(candidate):
                os.remove(candidate)

    def _emit(self, action: str, effect_id: str, scope: dict,
              actor: str) -> None:
        from tools.cosmos_studio_app import _now_iso
        cosmos_studio_app._append_effect_event(
            action, effect_id, scope, _now_iso(), actor)

    def _write_graph(self, records: list[dict]) -> None:
        with open(self._graph_path, "w", encoding="utf-8") as handle:
            json.dump({"nodes": records}, handle)

    def test_reconciliation_counts_match_sources_1to1(self) -> None:
        """CD-001: every counter equals direct counts over the sources."""
        self._emit("submitted", "fx:1",
                   {"action": "terminal.exec", "command": "x"}, "cosmos:actor:A")
        self._emit("approved", "fx:1",
                   {"action": "terminal.exec", "command": "x"}, "cosmos:user")
        self._emit("completed", "fx:1",
                   {"action": "terminal.exec", "command": "x"}, "cosmos:studio")
        self._emit("submitted", "fx:2",
                   {"action": "workspace.patch", "path": "p"}, "cosmos:actor:B")
        self._emit("denied", "fx:2",
                   {"action": "workspace.patch", "path": "p"}, "cosmos:user")
        self._emit("chat.dispatch", "chat:1",
                   {"action": "chat.dispatch", "model": "m1"}, "cosmos:studio")
        self._emit("chat.dispatch", "chat:2",
                   {"action": "chat.dispatch", "model": "m2"}, "cosmos:studio")
        # PV-D4 epistemic fixture: claims, invalidation, rejected approach,
        # decision (durable actions from the PV-D1/D2/D3 modules).
        self._emit("claim.recorded", "claim:1",
                   {"action": "claim.recorded", "claim": "docs-backed claim",
                    "claim_type": "provider_api_behavior",
                    "task_ref": "cosmos:task:t", "admitted": True,
                    "required_class": "A", "best_class": "A"},
                   "cosmos:studio")
        self._emit("claim.recorded", "claim:2",
                   {"action": "claim.recorded", "claim": "inference-backed claim",
                    "claim_type": "provider_api_behavior",
                    "task_ref": "cosmos:task:t", "admitted": False,
                    "required_class": "A", "best_class": "D"},
                   "cosmos:studio")
        self._emit("claim.invalidated", "claim:1",
                   {"action": "claim.invalidated", "claim_ref": "claim:1",
                    "reason": "provider removed the flag"},
                   "cosmos:user")
        self._emit("hypothesis.rejected", "hyp:1",
                   {"action": "hypothesis.rejected", "hypothesis": "implicit flow",
                    "failure_reason": "no redirect URI", "task_ref": "cosmos:task:t"},
                   "cosmos:actor:A")
        self._emit("decision.recorded", "dec:1",
                   {"action": "decision.recorded", "decision": "use auth flow B",
                    "task_ref": "cosmos:task:t", "claim_refs": ["claim:1"]},
                   "cosmos:actor:B")
        self._write_graph([_knowledge("active"), _knowledge("active"),
                           _knowledge("stale"), _knowledge("superseded")])

        report = build_delta_report(
            effect_log=load_effect_log(self._log_path),
            knowledge=load_graph_knowledge(self._graph_path),
            subject={"note": "fixture source"},
        )

        events = load_effect_log(self._log_path)
        knowledge = load_graph_knowledge(self._graph_path)
        a = report["attribution"]
        self.assertEqual(a["effects_submitted"]["count"],
                         len([e for e in events if e["action"] == "submitted"]))
        self.assertEqual(a["effects_denied"]["count"],
                         len([e for e in events if e["action"] == "denied"]))
        self.assertEqual(a["effects_executed"]["count"],
                         len([e for e in events if e["action"] == "completed"]))
        self.assertEqual(a["effects_failed"]["count"], 0)
        self.assertEqual(a["model_dispatches_attributed"]["count"],
                         len([e for e in events
                              if e["action"] == "chat.dispatch"]))
        self.assertEqual(a["stale_knowledge_records"]["count"],
                         len([k for k in knowledge
                              if k["lifecycle_state"]
                              in ("stale", "superseded")]))
        self.assertEqual(a["active_knowledge_records"]["count"],
                         len([k for k in knowledge
                              if k["lifecycle_state"] == "active"]))
        self.assertEqual(report["schema"], DELTA_REPORT_SCHEMA)
        self.assertIn("studio.durable_effect_log", report["sources"])
        self.assertIn("cosmos.world_graph.knowledge", report["sources"])
        # PV-D4: epistemic counters reconcile 1-to-1 with durable records.
        ep = report["epistemic"]
        self.assertEqual(ep["claims_recorded"]["count"],
                         len([e for e in events if e["action"] == "claim.recorded"]))
        self.assertEqual(ep["claims_admitted"]["count"], 1)
        self.assertEqual(ep["claims_not_admitted"]["count"], 1)
        self.assertEqual(ep["claims_invalidated"]["count"],
                         len([e for e in events
                              if e["action"] == "claim.invalidated"]))
        self.assertEqual(ep["rejected_approaches_recorded"]["count"],
                         len([e for e in events
                              if e["action"] == "hypothesis.rejected"]))
        self.assertIsNone(ep["rejected_approaches_recalled"]["count"])
        self.assertEqual(ep["rejected_approaches_recalled"]["status"], "not_observed")
        self.assertEqual(ep["decisions_recorded"]["count"],
                         len([e for e in events
                              if e["action"] == "decision.recorded"]))

    def test_projection_is_read_only(self) -> None:
        """CD-002: building a report must not modify any source."""
        self._emit("submitted", "fx:1",
                   {"action": "terminal.exec", "command": "x"}, "cosmos:actor:A")
        self._write_graph([_knowledge("active"), _knowledge("stale")])
        before_log = Path(self._log_path).read_bytes()
        before_graph = Path(self._graph_path).read_bytes()

        build_delta_report(
            effect_log=load_effect_log(self._log_path),
            knowledge=load_graph_knowledge(self._graph_path),
        )
        build_delta_report(
            effect_log=load_effect_log(self._log_path),
            knowledge=load_graph_knowledge(self._graph_path),
        )

        self.assertEqual(Path(self._log_path).read_bytes(), before_log)
        self.assertEqual(Path(self._graph_path).read_bytes(), before_graph)

    def test_no_fabrication_on_empty_sources(self) -> None:
        """CD-003: absence of evidence yields zeros and nulls, never filler."""
        report = build_delta_report()
        self.assertEqual(report["schema"], DELTA_REPORT_SCHEMA)
        for counter in report["attribution"].values():
            self.assertEqual(counter["count"], 0)
        for key, counter in report["epistemic"].items():
            self.assertEqual(counter["count"], None if key == "rejected_approaches_recalled" else 0)
        self.assertEqual(report["actor_contribution"]["actors"], [])
        self.assertEqual(report["actor_contribution"]["agent_switches"], [])
        self.assertEqual(report["actor_contribution"]["model_dispatch_share"], {})
        self.assertEqual(report["sources"], [])

    def test_agent_switches_and_model_dispatch_share(self) -> None:
        self._emit("submitted", "fx:1", {"action": "terminal.exec"}, "actor:a")
        self._emit("submitted", "fx:2", {"action": "terminal.exec"}, "actor:a")
        self._emit("submitted", "fx:3", {"action": "terminal.exec"}, "actor:b")
        self._emit("submitted", "fx:4", {"action": "terminal.exec"}, "actor:b")
        self._emit("chat.dispatch", "chat:1",
                   {"action": "chat.dispatch", "model": "model-x"}, "actor:b")
        self._emit("chat.dispatch", "chat:2",
                   {"action": "chat.dispatch", "model": "model-x"}, "actor:b")
        self._emit("chat.dispatch", "chat:3",
                   {"action": "chat.dispatch", "model": "model-y"}, "actor:b")

        report = build_delta_report(effect_log=load_effect_log(self._log_path))

        switches = report["actor_contribution"]["agent_switches"]
        self.assertEqual(switches, [])
        self.assertEqual(report["actor_contribution"]["handoff_status"], "not_observed")
        self.assertEqual(report["actor_contribution"]["observed_agent_transitions"], [])
        share = report["actor_contribution"]["model_dispatch_share"]
        self.assertEqual(share, {"model-x": 2, "model-y": 1})
        actors = {a["actor_ref"]: a
                  for a in report["actor_contribution"]["actors"]}
        self.assertEqual(actors["actor:a"]["events"], 2)
        self.assertEqual(actors["actor:b"]["events"], 5)
        self.assertIsNone(actors["actor:a"]["error_rate"])  # no outcomes yet


def event(event_id: str, timestamp: str, **scope) -> dict:
    return {"event_id": event_id, "timestamp": timestamp,
            "action": "submitted", "actor": "harness:codex", "scope": scope}


class TestScopedVisibility(unittest.TestCase):
    def test_subject_is_a_real_filter_and_unknown_scope_does_not_match(self):
        events = [event("a", "2026-09-08T12:00:00Z", task_ref="a"),
                  event("b", "2026-09-08T12:01:00Z", task_ref="b"),
                  event("unknown", "2026-09-08T12:02:00Z")]
        report = build_delta_report(effect_log=events, subject={"task_ref": "a"})
        self.assertEqual(report["attribution"]["effects_submitted"]["count"], 1)
        self.assertEqual(report["filters"], {"task_ref": "a"})
        self.assertEqual(build_delta_report(effect_log=events, subject={"task_ref": "missing"})
                         ["attribution"]["effects_submitted"]["count"], 0)
        with self.assertRaises(ValueError):
            build_delta_report(effect_log=events, subject={"task_ref": "a"}, filters={"task_ref": "b"})

    def test_human_system_events_and_cross_task_activity_are_not_handoffs(self):
        events = [event("a", "2026-09-08T12:00:00Z", task_ref="a"),
                  event("b", "2026-09-08T12:01:00Z", task_ref="b"),
                  event("human", "2026-09-08T12:02:00Z", task_ref="a"),
                  event("system", "2026-09-08T12:03:00Z", task_ref="a"),
                  event("c", "2026-09-08T12:04:00Z", task_ref="a")]
        events[1]["actor"] = "harness:cline"
        events[2]["actor"] = "cosmos:user"
        events[3]["actor"] = "cosmos:studio"
        events[4]["actor"] = "harness:cline"
        contribution = build_delta_report(effect_log=events)["actor_contribution"]
        self.assertEqual(contribution["agent_switches"], [])
        transitions = contribution["observed_agent_transitions"]
        self.assertEqual(len(transitions), 1)
        self.assertEqual((transitions[0]["from"], transitions[0]["to"], transitions[0]["task_ref"]),
                         ("harness:codex", "harness:cline", "a"))
        self.assertTrue(transitions[0]["derived"])

    def test_outcome_denominator_and_inventory_are_explicit(self):
        events = [{"action": "failed", "actor": "cosmos:studio"},
                  {"action": "completed", "actor": "cosmos:studio"},
                  {"action": "submitted", "actor": "cosmos:studio"}]
        report = build_delta_report(effect_log=events, knowledge=[_knowledge("stale")])
        actor = report["actor_contribution"]["actors"][0]
        self.assertEqual(actor["outcomes_recorded"], 2)
        self.assertEqual(actor["error_rate"], 0.5)
        self.assertIn("not task binding", report["metric_semantics"]["knowledge_records"])

    def test_filter_matrix_groups_and_pagination_cover_all_matches(self):
        base = {"task_ref": "t", "project_ref": "p", "world_ref": "w", "session_id": "s", "model": "m"}
        events = [event(str(i), "2026-09-08T12:00:00Z", **base) for i in range(5)]
        for key in base:
            other = {**base, key: "other"}
            events.append(event(key, "2026-09-08T12:00:00Z", **other))
        original = json.dumps(events, sort_keys=True)
        page = query_events(list(reversed(events)), **base, group_by="model", limit=2)
        self.assertEqual(page["count"], 5)
        self.assertEqual(page["total"], 5)
        self.assertEqual(page["groups"], {"m": 5})
        self.assertEqual([e["event_id"] for e in page["events"]], ["4", "3"])
        pages = list(page["events"])
        while page["next_offset"] is not None:
            page = query_events(events, **base, limit=2, offset=page["next_offset"])
            pages.extend(page["events"])
        self.assertEqual([e["event_id"] for e in pages], ["4", "3", "2", "1", "0"])
        self.assertEqual(json.dumps(events, sort_keys=True), original)
        self.assertEqual(query_events(events, **base, group_by="project_ref")["groups"], {"p": 5})

    def test_timezones_date_bounds_and_unknown_timestamps(self):
        events = [event("outside", "2026-09-08T01:00:00+02:00"),
                  event("inside", "2026-09-08T23:45:00-00:00"),
                  event("next", "2026-09-09T00:00:00Z"),
                  event("bad", "bad"), event("naive", "2026-09-08T00:00:00")]
        result = query_events(events, since="2026-09-08", until="2026-09-08", group_by="day")
        self.assertEqual([e["event_id"] for e in result["events"]], ["inside", "naive"])
        self.assertEqual(result["groups"], {"2026-09-08": 2})
        self.assertEqual(query_events(events, group_by="day")["groups"]["?"], 1)
        self.assertTrue(derive_sessions(events))  # mixed naive/aware no crash

    def test_invalid_query_is_an_error_not_an_unfiltered_result(self):
        for params in ({"offset": -1}, {"limit": 0}, {"limit": True},
                       {"since": "garbage"}, {"until": "garbage"},
                       {"since": "2026-09-09", "until": "2026-09-08"}, {"order": "random"}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                query_events([], **params)


class TestModelComparisonAuditEngine(unittest.TestCase):
    def test_model_comparison_matrix_and_resumption_breakdown(self) -> None:
        events = [
            {
                "event_id": "e1",
                "timestamp": "2026-09-08T12:00:00Z",
                "action": "chat.dispatch",
                "actor": "user:alice",
                "scope": {"model": "gpt-4o-mini", "status_code": 200, "resumption": "bound_resume"},
            },
            {
                "event_id": "e2",
                "timestamp": "2026-09-08T12:01:00Z",
                "action": "chat.dispatch",
                "actor": "user:bob",
                "scope": {"model": "gpt-4o-mini", "status_code": 200, "cold_start": True},
            },
            {
                "event_id": "e3",
                "timestamp": "2026-09-08T12:02:00Z",
                "action": "chat.dispatch",
                "actor": "user:alice",
                "scope": {"model": "deepseek-v3", "status_code": 200},
            },
            {
                "event_id": "e4",
                "timestamp": "2026-09-08T12:03:00Z",
                "action": "chat.dispatch",
                "actor": "user:alice",
                "scope": {"model": "deepseek-v3", "status_code": 500},
            },
        ]
        report = build_delta_report(effect_log=events)
        contribution = report["actor_contribution"]
        self.assertIn("model_comparison", contribution)
        self.assertIn("resumption_summary", contribution)

        mc = {m["model"]: m for m in contribution["model_comparison"]}
        self.assertIn("gpt-4o-mini", mc)
        self.assertIn("deepseek-v3", mc)

        gpt = mc["gpt-4o-mini"]
        self.assertEqual(gpt["total_dispatches"], 2)
        self.assertEqual(gpt["successful_dispatches"], 2)
        self.assertEqual(gpt["failed_dispatches"], 0)
        self.assertEqual(gpt["success_rate"], 1.0)
        self.assertEqual(gpt["error_rate"], 0.0)
        self.assertEqual(gpt["resumption_breakdown"]["bound_resume"], 1)
        self.assertEqual(gpt["resumption_breakdown"]["cold_start"], 1)
        self.assertEqual(gpt["resumption_breakdown"]["unclassified"], 0)

        ds = mc["deepseek-v3"]
        self.assertEqual(ds["total_dispatches"], 2)
        self.assertEqual(ds["successful_dispatches"], 1)
        self.assertEqual(ds["failed_dispatches"], 1)
        self.assertEqual(ds["success_rate"], 0.5)
        self.assertEqual(ds["error_rate"], 0.5)
        self.assertEqual(ds["resumption_breakdown"]["unclassified"], 2)

        summary = contribution["resumption_summary"]
        self.assertEqual(summary["bound_resume"], 1)
        self.assertEqual(summary["cold_start"], 1)
        self.assertEqual(summary["unclassified"], 2)

    def test_observed_agent_transitions_resumption_classification(self) -> None:
        events = [
            {
                "event_id": "t1",
                "timestamp": "2026-09-08T12:00:00Z",
                "action": "submitted",
                "actor": "harness:codex",
                "scope": {"task_ref": "task:resume-1"},
            },
            {
                "event_id": "t2",
                "timestamp": "2026-09-08T12:01:00Z",
                "action": "submitted",
                "actor": "harness:cline",
                "scope": {"task_ref": "task:resume-1", "binding_ref": "bind:999"},
            },
            {
                "event_id": "t3",
                "timestamp": "2026-09-08T12:02:00Z",
                "action": "submitted",
                "actor": "harness:opencode",
                "scope": {"task_ref": "task:resume-1", "cold_start": True},
            },
        ]
        report = build_delta_report(effect_log=events)
        transitions = report["actor_contribution"]["observed_agent_transitions"]
        self.assertEqual(len(transitions), 2)
        self.assertEqual(transitions[0]["from"], "harness:codex")
        self.assertEqual(transitions[0]["to"], "harness:cline")
        self.assertEqual(transitions[0]["resumption"], "bound_resume")

        self.assertEqual(transitions[1]["from"], "harness:cline")
        self.assertEqual(transitions[1]["to"], "harness:opencode")
        self.assertEqual(transitions[1]["resumption"], "cold_start")

    def test_compare_model_performance_audit_engine(self) -> None:
        events = [
            {
                "event_id": "c1",
                "timestamp": "2026-09-08T12:00:00Z",
                "action": "chat.dispatch",
                "actor": "operator:primary",
                "scope": {"model": "gpt-4o", "status_code": 200, "resumption": "bound_resume"},
            },
            {
                "event_id": "c2",
                "timestamp": "2026-09-08T12:01:00Z",
                "action": "chat.dispatch",
                "actor": "operator:primary",
                "scope": {"model": "claude-3-5-sonnet", "status_code": 500},
            },
        ]
        audit = compare_model_performance(events)
        self.assertEqual(audit["schema"], "cosmos.model-comparison-audit/1")
        self.assertEqual(audit["models_evaluated"], 2)
        self.assertIn("gpt-4o", audit["model_matrix"])
        self.assertIn("claude-3-5-sonnet", audit["model_matrix"])
        self.assertEqual(audit["constant_measuring_plane"], "Cosmos Platform")

        head_to_head = audit["head_to_head"]
        self.assertTrue(head_to_head)
        self.assertIn("baseline_model", head_to_head)
        self.assertIn("comparison_model", head_to_head)
        self.assertIn("success_rate_delta", head_to_head)


class LoadLiveEventsTests(unittest.TestCase):
    def setUp(self):
        from runtime.cosmos_runtime.telemetry import bus as bus_module
        bus_module.reset_telemetry_bus()
        self.addCleanup(bus_module.reset_telemetry_bus)

    def test_combines_effect_log_and_telemetry_bus_deduplicated(self):
        from tools.cosmos_delta import load_live_events
        from runtime.cosmos_runtime.telemetry.bus import get_telemetry_bus
        from runtime.cosmos_runtime.telemetry.events import CorrelationContext, TripartiteComponent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio_dir = root / ".cosmos" / "studio"
            studio_dir.mkdir(parents=True)
            (studio_dir / "effect-log.jsonl").write_text(
                json.dumps({"event_id": "eff:disk-1", "action": "completed", "timestamp": "2026-09-09T20:00:00Z", "actor": "harness:cline", "scope": {}}) + "\n",
                encoding="utf-8",
            )

            bus = get_telemetry_bus(root)
            bus.emit(
                component=TripartiteComponent.MODEL,
                category="dispatch",
                action="chat.dispatch",
                payload={},
                correlation=CorrelationContext(session_id="s1", task_ref="task:1", harness_id="cline", model_id="gpt-4o"),
            )

            events = load_live_events(root)
            event_ids = {e["event_id"] for e in events}
            self.assertIn("eff:disk-1", event_ids)
            bus_events = [e for e in events if e.get("action") == "chat.dispatch"]
            self.assertEqual(len(bus_events), 1)
            self.assertEqual(bus_events[0]["scope"]["harness"], "cline")
            self.assertEqual(bus_events[0]["scope"]["model"], "gpt-4o")
            self.assertEqual(bus_events[0]["scope"]["task_ref"], "task:1")

    def test_deduplicates_by_event_id_when_present_in_both_sources(self):
        from tools.cosmos_delta import load_live_events
        from runtime.cosmos_runtime.telemetry.bus import get_telemetry_bus
        from runtime.cosmos_runtime.telemetry.events import CorrelationContext, TripartiteComponent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bus = get_telemetry_bus(root)
            event = bus.emit(
                component=TripartiteComponent.MODEL,
                category="dispatch",
                action="chat.dispatch",
                payload={},
                correlation=CorrelationContext(session_id="s1"),
            )

            studio_dir = root / ".cosmos" / "studio"
            studio_dir.mkdir(parents=True)
            (studio_dir / "effect-log.jsonl").write_text(
                json.dumps({"event_id": event.event_id, "action": "duplicate-on-disk", "timestamp": "2026-09-09T20:00:00Z", "actor": "harness:cline", "scope": {}}) + "\n",
                encoding="utf-8",
            )

            events = load_live_events(root)
            matching = [e for e in events if e["event_id"] == event.event_id]
            self.assertEqual(len(matching), 1)

    def test_include_bus_false_reads_only_effect_log(self):
        from tools.cosmos_delta import load_live_events

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio_dir = root / ".cosmos" / "studio"
            studio_dir.mkdir(parents=True)
            (studio_dir / "effect-log.jsonl").write_text(
                json.dumps({"event_id": "eff:only", "action": "completed", "timestamp": "2026-09-09T20:00:00Z", "actor": "harness:cline", "scope": {}}) + "\n",
                encoding="utf-8",
            )
            events = load_live_events(root, include_bus=False)
            self.assertEqual([e["event_id"] for e in events], ["eff:only"])


if __name__ == "__main__":
    unittest.main()

