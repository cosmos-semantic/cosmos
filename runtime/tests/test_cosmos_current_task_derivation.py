"""Regression guards for current-task derivation (program W1a.01, rule R-0).

Encodes the 2026-09-16 audit failure: Cosmos reported "Phase 3 canonical
context-binding map" as the current task because it (a) ignored `**Status: X**`
and `**Current next Task:**` declarations, (b) rewarded COMPLETE statuses,
(c) scored the word "binding" inside "context-binding" as a rule, and
(d) guessed the highest-scoring line when nothing was declared.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools import cosmos_developer_world as world


class CurrentTaskDerivationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-current-task-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, relative: str, text: str) -> str:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return relative

    def objective(self, *paths: str):
        return world._current_objective(world._knowledge_candidates(self.root, list(paths)))

    def test_audit_regression_completed_phase_with_binding_word_is_not_current(self):
        spec = self.write("spec/context-binding/README.md", "# Context binding\n\n**Status:** Phase 3 canonical context-binding map\n")
        roadmap = self.write(
            "docs/ROADMAP.md",
            "# Roadmap\n\n## Phase 3\n\n**Status: COMPLETE**\n\n"
            "## ACTIVE PROGRAM\n\n**Status: IN PROGRESS**\n\n"
            "**Current next Task:** Implement the enforcement spine.\n",
        )
        objective, source = self.objective(spec, roadmap)
        self.assertEqual(objective, "Implement the enforcement spine.")
        self.assertEqual(source["path"], "docs/ROADMAP.md")

    def test_inline_bold_label_form_is_recognized(self):
        doc = self.write("docs/STATUS.md", "# Status\n\n**Current task: Ship the check runner**\n")
        objective, _ = self.objective(doc)
        self.assertEqual(objective, "Ship the check runner")

    def test_completed_and_none_declarations_are_never_current(self):
        doc = self.write(
            "docs/ROADMAP.md",
            "# Roadmap\n\n**Current next Task:** None — Workstream 5 complete.\n\n"
            "**Current next Task:** COMPLETE — nothing left.\n",
        )
        objective, source = self.objective(doc)
        self.assertEqual(objective, world.UNDECLARED_OBJECTIVE)
        self.assertIsNone(source)

    def test_no_declaration_reports_undeclared_instead_of_guessing(self):
        doc = self.write("docs/PLAN.md", "# Plan\n\nWe MUST keep the tests green. The current build is ready.\n")
        objective, source = self.objective(doc)
        self.assertEqual(objective, world.UNDECLARED_OBJECTIVE)
        self.assertIsNone(source)

    def test_pointer_is_followed_one_hop_to_tracker(self):
        self.write("docs/plans/TRACKER.md", "# Tracker\n\n**Current task:** W1a.02 Remove hardcoded active phase\n")
        roadmap = self.write("docs/ROADMAP.md", "# Roadmap\n\n**Current next Task:** see `docs/plans/TRACKER.md`\n")
        objective, source = self.objective(roadmap)
        self.assertEqual(objective, "W1a.02 Remove hardcoded active phase")
        self.assertEqual(source["path"], "docs/plans/TRACKER.md")
        self.assertEqual(source["via"], "docs/ROADMAP.md")

    def test_bare_pointer_without_file_is_not_an_objective(self):
        roadmap = self.write("docs/ROADMAP.md", "# Roadmap\n\n**Current next Task:** see tracker.\n")
        objective, _ = self.objective(roadmap)
        self.assertEqual(objective, world.UNDECLARED_OBJECTIVE)

    def test_pointer_outside_project_root_is_not_followed(self):
        outside = Path(self._tmp.name).parent / "cosmos-outside-tracker.md"
        roadmap = self.write("docs/ROADMAP.md", f"# Roadmap\n\n**Current next Task:** see `../../{outside.name}`\n")
        objective, _ = self.objective(roadmap)
        self.assertEqual(objective, world.UNDECLARED_OBJECTIVE)

    def test_explicit_marker_takes_precedence(self):
        doc = self.write(
            "docs/ROADMAP.md",
            "# Roadmap\n\n**Next:** Something older.\n\n<!-- cosmos:current-task: W1a.03 Fix graph rebuild -->\n",
        )
        objective, source = self.objective(doc)
        self.assertEqual(objective, "W1a.03 Fix graph rebuild")
        self.assertEqual(source["label"], "marker")

    def test_marker_via_pointer_beats_stale_labels_and_conflicts_are_reported(self):
        stale = self.write(
            "docs/verification/OLD-TASK-RECORD.md",
            "# Old record\n\n**Current next Task:** `P4.02` — Build the Codex profile.\n",
        )
        self.write(
            "docs/plans/TRACKER.md",
            "# Tracker\n\n<!-- cosmos:current-task: W1a.02 Remove hardcoded phase -->\n"
            "**Current task:** W1a.02 Remove hardcoded phase\n",
        )
        roadmap = self.write("docs/ROADMAP.md", "# Roadmap\n\n**Current next Task:** see `docs/plans/TRACKER.md`\n")
        candidates = world._knowledge_candidates(self.root, [stale, roadmap])
        objective, source = world._current_objective(candidates)
        self.assertEqual(objective, "W1a.02 Remove hardcoded phase")
        self.assertEqual(source["label"], "marker")
        conflicts = world._declaration_conflicts(candidates, source)
        self.assertEqual([c["path"] for c in conflicts], ["docs/verification/OLD-TASK-RECORD.md"])

    def test_historical_record_never_declares_current_work(self):
        record = self.write(
            "docs/verification/OLD.md",
            "# Old\n\n**Current next Task:** `P4.02` — Build the Codex profile.\n\n"
            "<!-- cosmos:historical: superseded record -->\n",
        )
        objective, source = self.objective(record)
        self.assertEqual(objective, world.UNDECLARED_OBJECTIVE)
        candidates = world._knowledge_candidates(self.root, [record])
        self.assertTrue(all(c.get("historical") for c in candidates))
        self.assertEqual(world._declaration_conflicts(candidates, None), [])

    def test_markers_described_in_prose_are_not_markers(self):
        # Regression 2026-09-17: the tracker mentioned `<!-- cosmos:historical -->` in a task
        # description and was treated as historical, erasing the current task.
        tracker = self.write(
            "docs/plans/TRACKER.md",
            "# Tracker\n\n<!-- cosmos:current-task: W1a.05 Review helper agent -->\n"
            "**Current task:** W1a.05 Review helper agent\n\n"
            "- [x] W1a.01c `<!-- cosmos:historical -->` marker so records never declare work\n"
            "- [x] Tracker declares via `<!-- cosmos:current-task: X -->` marker\n",
        )
        objective, source = self.objective(tracker)
        self.assertEqual(objective, "W1a.05 Review helper agent")
        self.assertEqual(source["label"], "marker")
        candidates = world._knowledge_candidates(self.root, [tracker])
        self.assertFalse(any(c.get("historical") for c in candidates))
        self.assertEqual([c for c in candidates if c.get("label") == "marker"].__len__(), 1)

    def test_hyphenated_binding_word_is_not_a_rule(self):
        self.assertIsNone(world.BINDING_RE.search("Phase 3 canonical context-binding map"))
        self.assertIsNotNone(world.BINDING_RE.search("This rule is BINDING until the audit passes"))

    def test_backlog_overrides_stale_tracker_marker_and_preserves_markdown_fallback(self):
        import json
        import os
        import shutil
        from unittest import mock
        from tools import cosmos_next as nxt
        from tools import cosmos_session_start as session
        from tools.cosmos15_operator import bootstrap_developer_project

        claims = Path(tempfile.mkdtemp(prefix="cosmos-derivation-claims-"))
        self.addCleanup(shutil.rmtree, claims, True)
        (self.root / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
        (self.root / "cosmos.environment.json").write_text(
            '{"environment_id": "cosmos:environment:developer:sample"}', encoding="utf-8")
        self.write(
            "docs/plans/2026-09-16-ASSURANCE-KERNEL-TRACKER.md",
            "# Tracker\n\n<!-- cosmos:current-task: STALE MARKDOWN MARKER -->\n",
        )
        for args in (["init", "-q", "-b", "main"], ["config", "user.name", "t"], ["config", "user.email", "t@e.invalid"],
                     ["add", "-A"], ["commit", "-q", "-m", "seed"]):
            world._run_git(self.root, *args)

        with mock.patch.dict(os.environ, {nxt.HOME_ENV: str(claims)}):
            # Without docs/backlog.json, markdown fallback drives both project world and session facts.
            bootstrap_developer_project(self.root, force=True)
            res_md = world.refresh_project_world(self.root)
            self.assertEqual(res_md["current_objective"], "STALE MARKDOWN MARKER")
            self.assertEqual(session.current_task_facts(self.root)["objective"], "STALE MARKDOWN MARKER")

            # Simulate an older projection version cache and add docs/backlog.json: backlog takes over.
            state_path = self.root / world.STATE_RELATIVE
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["projection_version"] = 2
            state_path.write_text(json.dumps(state), encoding="utf-8")

            self.write(
                "docs/backlog.json",
                json.dumps({
                    "schema": "cosmos.backlog/1",
                    "items": [{"id": "F-010", "kind": "feature", "status": "open",
                               "title": "Generated backlog task", "now_possible": "Works", "proof": "pytest"}],
                }),
            )
            res_gen = world.refresh_project_world(self.root)
            self.assertTrue(res_gen["refreshed"])
            self.assertIn("F-010 — Generated backlog task", res_gen["current_objective"])
            self.assertNotIn("STALE MARKDOWN MARKER", res_gen["current_objective"])
            self.assertEqual(res_gen["current_conflicts"], [])
            facts = session.current_task_facts(self.root)
            self.assertEqual(facts["source"], "docs/backlog.json")
            self.assertIn("F-010 — Generated backlog task", facts["objective"])


if __name__ == "__main__":
    unittest.main()
