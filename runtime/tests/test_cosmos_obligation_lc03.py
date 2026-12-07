"""LC0.3 regression guards: every canonical LC work-unit bullet is a durable obligation.

Two properties are proven here:

1. Deterministic extraction: the launch-convergence master plan declares exactly
   178 canonical ``LCn.nn`` work-unit bullets via the ``work-unit-bullet``
   extractor, with clean statements (no leftover bold markers).
2. Aliases operate in the **production** pipeline, not only in ``reconcile()``
   reporting: ``sources.json`` alias -> ``load_sources`` -> ``extract_all`` ->
   ``plan_sync`` -> ``sync`` -> ``load_registry`` remaps the canonical citation
   onto the target obligation. With the one governed alias
   (``LC4.7 -> OBL-PROGRAM-P2.4``) the durable arithmetic is 140 OPENED +
   141 CITATION_ADDED = 281 appended events (723 + 281 = 1004 total);
   ``OBL-LAUNCH-LC4.7`` never exists, and ``OBL-PROGRAM-P2.4`` carries both its
   historical citation and the canonical LC4.7 citation.
3. Aliases never fabricate their target: if the target is absent from the
   pre-sync registry, ``plan_sync`` raises ``ObligationError``, ``sync``
   writes zero events, neither the target nor the canonical source id is
   created, and ``reconcile`` reports the alias target invalid/unmapped with
   clean=false. The real LC4.7 mapping is unaffected because
   ``OBL-PROGRAM-P2.4`` already exists in the 723-event base.
4. Closure contract (LC0.3 rework): ONE deterministic certification-eligibility
   rule (``Obligation.certification_eligibility``) is shared verbatim by
   ``state``, ``certify``, ``plan_sync``'s durable REOPENED pass and
   ``auto_certify``. Declared-only work units are certifiable directly — with
   a bound PASS receipt and only while no citation is missing/conflicting —
   without ever being rewritten claimed-done; ordinary OPEN/IN_PROGRESS/
   WAITING sources never become certifiable; and Work-Unit binding accepts the
   governed alias's canonical identity (``authorized_work_units`` derives
   ``{P9.9, LC9.9}``-style identities from ``sources.json``, persisting
   nothing), so removing or retargeting the alias revokes that identity.

Repository-level tests are read-only (temp-project tests own their writes).
"""
from __future__ import annotations

import contextlib
import io
import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_obligations as obl
from tools.cosmos_check_runner import seal_receipt

REPO_ROOT = Path(__file__).resolve().parents[2]
LAUNCH_PLAN = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
PRIORITY_PLAN = "docs/plans/2026-09-17-EXECUTION-PRIORITY-PLAN.md"
# Position of the LC0.3 batch inside the append-only ledger (main's 723-line
# prefix is immutable, so this window is stable for the life of the ledger).
LC03_EVENTS_START = 723


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout.strip()


class TempLC03Base(unittest.TestCase):
    """Temp project with a PROGRAM work-unit-table source and a LAUNCH bullet source."""

    ALIASES = {"LC9.9": "OBL-PROGRAM-P9.9"}

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc03-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write(
            "docs/priority.md",
            "# Priority\n\n| ID | Task |\n|---|---|\n| P9.9 | Historical commitment |\n",
        )
        self.write(
            "docs/launch.md",
            "# Launch\n\n- **LC0.1 — First task.**\n- **LC9.9 — Aliased task.**\n- **LC0.2** — Third task.\n",
        )
        # An alias may only target an obligation that already exists *before*
        # the alias-bearing source is declared (aliases never fabricate their
        # target). Open the PROGRAM obligation first, then declare the launch
        # source together with its alias.
        self.write_sources(None, include_launch=False)
        obl.sync(self.root)
        self.write_sources(self.ALIASES)

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def write_sources(
        self,
        aliases: dict[str, str] | list[str] | None = None,
        *,
        include_launch: bool = True,
    ) -> None:
        launch: dict[str, object] = {
            "namespace": "LAUNCH",
            "path": "docs/launch.md",
            "extractors": ["work-unit-bullet"],
        }
        if aliases is not None:
            launch["aliases"] = aliases
        sources: list[dict[str, object]] = [
            {"namespace": "PROGRAM", "path": "docs/priority.md",
             "extractors": ["work-unit-table"]},
        ]
        if include_launch:
            sources.append(launch)
        config = {
            "schema": obl.SOURCES_SCHEMA,
            "sources": sources,
        }
        path = self.root / obl.SOURCES_RELATIVE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config, indent=2), encoding="utf-8")

    def run_cli(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = obl.main(["--root", str(self.root), *argv])
        return code, buffer.getvalue()


class ExtractorTests(unittest.TestCase):
    def test_work_unit_bullet_is_registered_and_matches_canonical_ids(self) -> None:
        self.assertIn("work-unit-bullet", obl.EXTRACTORS)
        for line, expected in (
            ("- **LC0.1 — task", "LC0.1"),
            ("- **LC12.8 — task", "LC12.8"),
            ("  * **LC4.7 — Commit/push cadence.**", "LC4.7"),
            ("| LC4.7 | not a bullet |", None),
            ("- [ ] LC4.7 checkbox form is not a bullet", None),
        ):
            match = obl.LC_BULLET_RE.match(line)
            if expected is None:
                self.assertIsNone(match, line)
            else:
                self.assertIsNotNone(match, line)
                assert match is not None
                self.assertEqual(match.group(1), expected)

    def test_statement_cleanup_three_bold_formats(self) -> None:
        text = (
            "- **LC4.7 — Commit/push cadence.** Long-lived work.\n"
            "- **LC0.1** — Task one.\n"
            "- **LC0.2 — Task two.\n"
        )
        cites = obl.extract_text(text, path="x.md", namespace="LAUNCH",
                                 extractors=["work-unit-bullet"])
        statements = {c.local_id: c.statement for c in cites}
        self.assertEqual(statements["LC4.7"], "Commit/push cadence. Long-lived work.")
        self.assertEqual(statements["LC0.1"], "Task one.")
        self.assertEqual(statements["LC0.2"], "Task two.")
        self.assertTrue(all("**" not in c.statement for c in cites))

    def test_repository_launch_plan_declares_exactly_178_canonical_bullets(self) -> None:
        text = (REPO_ROOT / LAUNCH_PLAN).read_text(encoding="utf-8")
        ids = [m.group(1) for line in text.splitlines()
               if (m := obl.LC_BULLET_RE.match(line))]
        self.assertEqual(len(ids), 178, "canonical LC task count changed")
        self.assertEqual(len(set(ids)), 178, "duplicate canonical LC ids")


class AliasProductionPipelineTests(TempLC03Base):
    """End-to-end: load_sources -> extract_all -> plan_sync -> sync -> load_registry."""

    def test_alias_flows_through_the_production_pipeline(self) -> None:
        # -- load_sources: alias declared by the governed source config -------
        sources = obl.load_sources(self.root)
        launch = next(s for s in sources if s["path"] == "docs/launch.md")
        self.assertEqual(launch.get("aliases"), self.ALIASES)

        # -- extract_all: production extraction remaps onto the target --------
        citations, missing = obl.extract_all(self.root)
        self.assertEqual(missing, [])
        obligation_ids = {c.obligation_id for c in citations}
        self.assertIn("OBL-PROGRAM-P9.9", obligation_ids)
        self.assertNotIn("OBL-LAUNCH-LC9.9", obligation_ids,
                         "alias must remap before the ledger ever sees it")
        aliased = [c for c in citations
                   if c.obligation_id == "OBL-PROGRAM-P9.9" and c.path == "docs/launch.md"]
        self.assertEqual(len(aliased), 1, "target must gain the canonical launch citation")
        self.assertEqual(aliased[0].local_id, "P9.9",
                         "identity is derived from the target (OBL-<NS>-<local>)")
        self.assertEqual(aliased[0].obligation_id,
                         f"OBL-{aliased[0].namespace}-{aliased[0].local_id}")
        self.assertEqual(aliased[0].alias_of, "OBL-LAUNCH-LC9.9",
                         "alias provenance must survive extraction (non-ledger)")
        ordinary = [c for c in citations
                    if c.obligation_id == "OBL-PROGRAM-P9.9" and c.path == "docs/priority.md"]
        self.assertTrue(ordinary, "priority-table citation missing")
        self.assertTrue(all(c.alias_of is None for c in ordinary),
                        "ordinary citations carry no alias provenance")

        # -- plan_sync: no OPENED for the aliased source id -------------------
        events, missing = obl.plan_sync(self.root)
        self.assertEqual(missing, [])
        opened_ids = {e["obligation_id"] for e in events if e["event"] == "OPENED"}
        self.assertNotIn("OBL-LAUNCH-LC9.9", opened_ids)
        # P9.9 was opened by the warm-up sync (it pre-exists the alias)
        self.assertEqual(opened_ids,
                         {"OBL-LAUNCH-LC0.1", "OBL-LAUNCH-LC0.2"})
        added_keys = {(e["obligation_id"], e["citation_key"]) for e in events
                      if e["event"] == "CITATION_ADDED"}
        self.assertIn(("OBL-PROGRAM-P9.9", "docs/launch.md#1"), added_keys)
        self.assertNotIn(("OBL-PROGRAM-P9.9", "docs/priority.md#1"), added_keys,
                         "the target's own citation was durable before the alias")

        # -- sync: exact arithmetic, then idempotent --------------------------
        result = obl.sync(self.root)
        self.assertEqual(result["appended"], 5)
        self.assertEqual(result["by_event"], {"OPENED": 2, "CITATION_ADDED": 3})
        self.assertEqual(obl.sync(self.root)["appended"], 0)

        # -- load_registry: durable shape ------------------------------------
        registry = obl.load_registry(self.root)
        self.assertNotIn("OBL-LAUNCH-LC9.9", registry)
        target = registry["OBL-PROGRAM-P9.9"]
        self.assertEqual({key.rsplit("#", 1)[0] for key in target.citations},
                         {"docs/priority.md", "docs/launch.md"})
        self.assertEqual(target.state, obl.OPEN)
        ledger_events = obl.read_events(self.root)
        self.assertFalse([e for e in ledger_events
                          if e.get("obligation_id") == "OBL-LAUNCH-LC9.9"],
                         "no ledger event may ever name the aliased source id")
        self.assertFalse([e for e in ledger_events
                          if e["event"] in ("CERTIFIED", "CANCELLED")],
                         "sync never certifies or cancels")

    def test_alias_to_absent_target_fails_closed_without_fabrication(self) -> None:
        """Adversarial: an alias to a nonexistent target must never create it.

        An alias means the canonical task maps onto an obligation that already
        existed before this source declaration. With the target absent from the
        pre-sync registry: plan_sync fails closed, sync writes zero events,
        neither target nor canonical fallback is opened, and reconcile reports
        the target invalid/unmapped with clean=false.
        """
        self.write_sources({"LC9.9": "OBL-PROGRAM-P7.7"})

        # extraction still remaps and preserves provenance (non-ledger) -------
        citations, missing = obl.extract_all(self.root)
        self.assertEqual(missing, [])
        aliased = [c for c in citations if c.obligation_id == "OBL-PROGRAM-P7.7"]
        self.assertEqual(len(aliased), 1)
        self.assertEqual(aliased[0].alias_of, "OBL-LAUNCH-LC9.9")

        # plan_sync fails closed ---------------------------------------------
        with self.assertRaises(obl.ObligationError):
            obl.plan_sync(self.root)

        # sync writes zero events; nothing is fabricated ---------------------
        before = obl.read_events(self.root)
        with self.assertRaises(obl.ObligationError):
            obl.sync(self.root)
        self.assertEqual(obl.read_events(self.root), before,
                         "sync must write zero events on an absent alias target")
        registry = obl.load_registry(self.root)
        self.assertNotIn("OBL-PROGRAM-P7.7", registry,
                         "the absent alias target must never be created")
        self.assertNotIn("OBL-LAUNCH-LC9.9", registry,
                         "the canonical source id must not open as a fallback")
        self.assertIn("OBL-PROGRAM-P9.9", registry,
                      "the priority-table row still opens its own obligation")

        # reconcile reports the alias target invalid/unmapped, clean=false ---
        result = obl.reconcile(self.root)
        self.assertFalse(result["clean"])
        self.assertIn("LC9.9", result["unmapped"])
        self.assertEqual(result["existing_mappings"], 0,
                         "an absent target is never an existing mapping")
        self.assertTrue(
            any("alias target OBL-PROGRAM-P7.7" in e for e in result["errors"]),
            f"expected invalid-alias error, got {result['errors']!r}",
        )

    def test_reconcile_buckets_the_alias_as_existing_mapping(self) -> None:
        # after warm-up (target durable) but before the launch source syncs:
        # the alias already counts as an existing mapping, nothing is unmapped
        # that maps to a missing obligation.
        result = obl.reconcile(self.root)
        self.assertEqual(sorted(result["unmapped"]), ["LC0.1", "LC0.2"])
        self.assertEqual(result["existing_mappings"], 1,
                         "alias to the pre-existing target is an existing mapping")
        obl.sync(self.root)
        result = obl.reconcile(self.root)
        self.assertEqual(result["canonical_tasks"], 3)
        self.assertEqual(result["existing_mappings"], 1)
        self.assertEqual(result["new_obligations"], 2)
        self.assertEqual(result["partial_overlaps"], 0)
        self.assertEqual(result["unmapped"], [])
        self.assertEqual(result["errors"], [])
        self.assertFalse(result["clean"],
                         "clean additionally requires exactly 178 canonical tasks")

    def test_alias_shapes_validate_fail_closed(self) -> None:
        for bad in (
            {"LC1.1": "NOT-AN-OBLIGATION"},
            {"LC1.1": "OBL-LAUNCH-LC1.1 "},  # trailing space
            [],                               # not a mapping
            {"": "OBL-PROGRAM-P1.1"},         # empty canonical key
        ):
            self.write_sources(bad)  # type: ignore[arg-type]
            with self.assertRaises(obl.ObligationError, msg=repr(bad)):
                obl.load_sources(self.root)

    def test_cli_drift_and_reconcile_exit_codes(self) -> None:
        code, _ = self.run_cli("drift")
        self.assertEqual(code, 1, "drift must block while the ledger is behind")
        code, _ = self.run_cli("reconcile")
        self.assertEqual(code, 1, "reconcile can never be clean at 3 canonical tasks")
        obl.sync(self.root)
        code, _ = self.run_cli("drift")
        self.assertEqual(code, 0, "drift must pass once in sync")
        code, _ = self.run_cli("reconcile")
        self.assertEqual(code, 1, "temp root has only 3 canonical tasks")


class ClosureContractTests(TempLC03Base):
    """LC0.3 closure contract: one shared eligibility rule + alias-aware binding.

    Proves every required adversarial property of the reworked contract:
    a declared LAUNCH work-unit certifies with a valid bound PASS receipt and
    stays CERTIFIED on replay; forged/failed/unreachable receipts, ordinary
    OPEN/IN_PROGRESS/WAITING sources, and missing/conflicting citations are
    all refused; the governed alias grants exactly one alternative Work-Unit
    identity which is revoked the moment the alias is removed or retargeted;
    a source change that breaks eligibility durably REOPENs, never leaving a
    stale certification. Uses a temp git repo + sealed fixture receipts; the
    repository-level invariants live in ``RepositoryRegressionTests``.
    """

    def setUp(self) -> None:
        super().setUp()
        # Ordinary checkbox obligations: open / in-progress / waiting / claimed.
        self.write(
            "docs/tracker.md",
            "# Tracker\n\n"
            "- [ ] W9.8 Ordinary open task\n"
            "- [~] W9.7 In progress task\n"
            "- [!] W9.6 Waiting task\n"
            "- [x] W9.5 Claimed done task\n",
        )
        self.write_contract_sources()
        _git(self.root, "init", "-q")
        obl.sync(self.root)

    def write_contract_sources(
        self,
        aliases: dict[str, str] | None = None,
        extra: list[dict[str, object]] | None = None,
    ) -> None:
        if aliases is None:
            aliases = self.ALIASES
        sources: list[dict[str, object]] = [
            {"namespace": "PROGRAM", "path": "docs/priority.md",
             "extractors": ["work-unit-table"]},
            {"namespace": "PROGRAM", "path": "docs/tracker.md",
             "extractors": ["checkbox"]},
            {"namespace": "LAUNCH", "path": "docs/launch.md",
             "extractors": ["work-unit-bullet"], "aliases": aliases},
        ]
        sources.extend(extra or [])
        self.write(
            str(obl.SOURCES_RELATIVE),
            json.dumps({"schema": obl.SOURCES_SCHEMA, "sources": sources}, indent=2),
        )

    def commit_with(self, message: str) -> str:
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", message)
        return _git(self.root, "rev-parse", "HEAD")

    def receipt(self, commit: str, **overrides) -> str:
        body = {
            "schema": "cosmos.check-receipt/1", "runner_version": "1.0.0",
            "target": {"commit": commit, "includes_uncommitted": False},
            "checks": [], "verdict": "PASS", "gate_verdict": "PASS",
        }
        body.update(overrides)
        sealed = seal_receipt(body)
        directory = self.root / obl.RECEIPTS_RELATIVE
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sealed['receipt_id']}.json").write_text(
            json.dumps(sealed), encoding="utf-8")
        return sealed["receipt_id"]

    def registry(self) -> dict[str, obl.Obligation]:
        return obl.load_registry(self.root)

    # -- proof 1: declared LAUNCH work-unit + valid bound PASS receipt --------
    def test_declared_launch_work_unit_certifies_with_bound_pass_receipt(self) -> None:
        commit = self.commit_with("materialize LC0.1\n\nWork-Unit: LC0.1")
        receipt = self.receipt(commit)
        obligation = self.registry()["OBL-LAUNCH-LC0.1"]
        self.assertEqual(obligation.source_state, obl.OPEN,
                         "declared work units must never project as claimed-done")
        self.assertEqual(obligation.state, obl.OPEN)
        self.assertTrue(obligation.certification_eligibility()[0])

        result = obl.certify(self.root, "OBL-LAUNCH-LC0.1", receipt)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(result["evidence"]["work_unit_commits"], [commit])
        self.assertTrue(
            (self.root / obl.DURABLE_RECEIPTS_RELATIVE / f"{receipt}.json").exists(),
            "certification must leave a durable receipt copy",
        )
        events = obl.read_events(self.root)
        self.assertEqual(events[-1]["event"], "CERTIFIED")
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])
        replayed = self.registry()["OBL-LAUNCH-LC0.1"]
        self.assertEqual(replayed.source_state, obl.OPEN)
        self.assertEqual(replayed.state, obl.CERTIFIED)

    # -- proof 9: certified declared work-unit remains CERTIFIED on replay ----
    def test_certified_declared_work_unit_remains_certified_on_replay(self) -> None:
        commit = self.commit_with("work\n\nWork-Unit: LC0.1")
        obl.certify(self.root, "OBL-LAUNCH-LC0.1", self.receipt(commit))
        self.assertEqual(self.registry()["OBL-LAUNCH-LC0.1"].state, obl.CERTIFIED)
        # While the sources stay eligible, plan_sync plans ZERO events — the
        # shared rule must not reopen what it just granted.
        pending, missing = obl.plan_sync(self.root)
        self.assertEqual(pending, [])
        self.assertEqual(missing, [])
        self.assertEqual(obl.sync(self.root)["appended"], 0)
        self.assertEqual(self.registry()["OBL-LAUNCH-LC0.1"].state, obl.CERTIFIED)
        # Replay (fresh load from ledger) is stable too, and double-certify
        # stays refused at the already-CERTIFIED gate.
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, "OBL-LAUNCH-LC0.1", self.receipt(commit))
        self.assertIn("already CERTIFIED", str(ctx.exception))

    # -- proof 2: forged / failed / unreachable receipts refused --------------
    def test_declared_work_unit_refuses_forged_failed_and_unreachable_receipts(self) -> None:
        commit = self.commit_with("work\n\nWork-Unit: LC0.1")
        forged = self.receipt(commit)
        path = self.root / obl.RECEIPTS_RELATIVE / f"{forged}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["verdict"] = "FAIL"  # content edited after sealing
        path.write_text(json.dumps(data), encoding="utf-8")
        for receipt in (
            forged,
            self.receipt(commit, gate_verdict="FAIL"),
            self.receipt("f" * 40),                       # unreachable commit
            self.receipt(commit,
                         target={"commit": commit, "includes_uncommitted": True}),
            "chk-00000000000000000000",                   # missing
        ):
            with self.assertRaises(obl.ObligationError, msg=receipt):
                obl.certify(self.root, "OBL-LAUNCH-LC0.1", receipt)
        obligation = self.registry()["OBL-LAUNCH-LC0.1"]
        self.assertIsNone(obligation.closure)
        self.assertEqual(obligation.state, obl.OPEN)

    # -- proofs 3 + 4: ordinary OPEN / IN_PROGRESS / WAITING refused ----------
    def test_ordinary_open_in_progress_and_waiting_sources_are_refused(self) -> None:
        commit = self.commit_with("work\n\nWork-Unit: W9.8, W9.7, W9.6")
        receipt = self.receipt(commit)
        registry = self.registry()
        for oid in ("OBL-PROGRAM-W9.8", "OBL-PROGRAM-W9.7", "OBL-PROGRAM-W9.6"):
            obligation = registry[oid]
            self.assertFalse(obligation.certification_eligibility()[0], oid)
            with self.assertRaises(obl.ObligationError, msg=oid) as ctx:
                obl.certify(self.root, oid, receipt)
            self.assertIn("not certification-eligible", str(ctx.exception))
        # Projections unchanged: no declared-only back door into these states.
        self.assertEqual(registry["OBL-PROGRAM-W9.8"].state, obl.OPEN)
        self.assertEqual(registry["OBL-PROGRAM-W9.7"].state, obl.IN_PROGRESS)
        self.assertEqual(registry["OBL-PROGRAM-W9.6"].state, obl.WAITING_OPERATOR)
        # The claimed-done checkbox path is preserved (still eligible).
        self.assertTrue(registry["OBL-PROGRAM-W9.5"].certification_eligibility()[0])

    # -- proof 5: missing / conflicting source refused ------------------------
    def test_missing_and_conflicting_sources_are_refused(self) -> None:
        # missing: strike LC0.2 from the plan; its lone citation goes missing
        # while the stale record still says declared — the guard must refuse.
        self.write(
            "docs/launch.md",
            "# Launch\n\n- **LC0.1 — First task.**\n- **LC9.9 — Aliased task.**\n",
        )
        obl.sync(self.root)
        commit = self.commit_with("work\n\nWork-Unit: LC0.2, W9.5")
        receipt = self.receipt(commit)
        obligation = self.registry()["OBL-LAUNCH-LC0.2"]
        self.assertTrue(obligation.missing_citations)
        self.assertEqual({c["state"] for c in obligation.citations.values()},
                         {"declared"})
        eligible, reason = obligation.certification_eligibility()
        self.assertFalse(eligible, "missing citation must invalidate")
        self.assertIn("missing", reason)
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, "OBL-LAUNCH-LC0.2", receipt)
        self.assertIn("missing", str(ctx.exception))

        # conflicting: the claimed-done W9.5 gains a second open citation.
        self.write("docs/other.md", "# Other\n\n- [ ] W9.5 Claimed done task\n")
        self.write_contract_sources(extra=[
            {"namespace": "PROGRAM", "path": "docs/other.md",
             "extractors": ["checkbox"]},
        ])
        obl.sync(self.root)
        conflicted = self.registry()["OBL-PROGRAM-W9.5"]
        self.assertTrue(conflicted.conflicting_citations)
        eligible, reason = conflicted.certification_eligibility()
        self.assertFalse(eligible, "conflicting citations must invalidate")
        self.assertIn("conflicting", reason)
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, "OBL-PROGRAM-W9.5", receipt)
        self.assertIn("conflicting", str(ctx.exception))

    # -- proof 6: mapped target accepts the canonical Work-Unit ---------------
    def test_aliased_target_binds_to_canonical_work_unit_identity(self) -> None:
        obligation = self.registry()["OBL-PROGRAM-P9.9"]
        self.assertEqual(
            obl.authorized_work_units(self.root, obligation), {"P9.9", "LC9.9"},
            "authorized identities = own local_id + governed alias canonical id",
        )
        commit = self.commit_with("canonical task\n\nWork-Unit: LC9.9")
        receipt = self.receipt(commit)
        result = obl.certify(self.root, "OBL-PROGRAM-P9.9", receipt)
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertEqual(result["evidence"]["work_unit_commits"], [commit])
        self.assertEqual(self.registry()["OBL-PROGRAM-P9.9"].state, obl.CERTIFIED)

    # -- proof 7: unrelated Work-Unit identity cannot certify the target ------
    def test_unrelated_work_unit_identity_cannot_certify_the_mapped_target(self) -> None:
        commit = self.commit_with("unrelated work\n\nWork-Unit: LC8.8")
        receipt = self.receipt(commit)
        obligation = self.registry()["OBL-PROGRAM-P9.9"]
        self.assertNotIn("LC8.8", obl.authorized_work_units(self.root, obligation))
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, "OBL-PROGRAM-P9.9", receipt)
        message = str(ctx.exception)
        self.assertIn("Work-Unit: P9.9", message)
        self.assertIn("Work-Unit: LC9.9", message)
        self.assertIsNone(self.registry()["OBL-PROGRAM-P9.9"].closure)

    # -- proof 8: removing/changing the alias revokes the identity ------------
    def test_removing_or_changing_the_authoritative_alias_invalidates_the_identity(self) -> None:
        self.assertIn(
            "LC9.9",
            obl.authorized_work_units(self.root,
                                      self.registry()["OBL-PROGRAM-P9.9"]),
        )
        commit = self.commit_with("canonical work\n\nWork-Unit: LC9.9")
        receipt = self.receipt(commit)

        # (a) retarget the alias: P9.9 loses LC9.9 immediately (nothing persisted)
        self.write_contract_sources(aliases={"LC9.9": "OBL-PROGRAM-P7.7"})
        self.assertNotIn(
            "LC9.9",
            obl.authorized_work_units(self.root,
                                      self.registry()["OBL-PROGRAM-P9.9"]),
        )
        with self.assertRaises(obl.ObligationError) as ctx:
            obl.certify(self.root, "OBL-PROGRAM-P9.9", receipt)
        self.assertIn("Work-Unit: P9.9", str(ctx.exception))
        self.assertNotIn("OBL-PROGRAM-P7.7", self.registry(),
                         "retargeting must never fabricate the new target")

        # (b) remove the alias entirely: only the local id remains authorized
        self.write_contract_sources(aliases={})
        self.assertEqual(
            obl.authorized_work_units(self.root,
                                      self.registry()["OBL-PROGRAM-P9.9"]),
            {"P9.9"},
        )
        with self.assertRaises(obl.ObligationError):
            obl.certify(self.root, "OBL-PROGRAM-P9.9", receipt)

    # -- proof 10: source change triggers durable REOPENED, never stale -------
    def test_source_change_making_it_non_certifiable_reopens_durably(self) -> None:
        commit = self.commit_with("work\n\nWork-Unit: LC0.1")
        obl.certify(self.root, "OBL-LAUNCH-LC0.1", self.receipt(commit))
        self.assertEqual(self.registry()["OBL-LAUNCH-LC0.1"].state, obl.CERTIFIED)

        # The declared citation disappears (work unit struck from the plan).
        self.write(
            "docs/launch.md",
            "# Launch\n\n- **LC9.9 — Aliased task.**\n- **LC0.2** — Third task.\n",
        )
        result = obl.sync(self.root)
        self.assertEqual(result["by_event"].get("REOPENED"), 1)
        obligation = self.registry()["OBL-LAUNCH-LC0.1"]
        self.assertIsNone(obligation.closure)
        self.assertNotEqual(obligation.state, obl.CERTIFIED,
                            "a stale CERTIFIED must never project")
        self.assertTrue(obl.verify_ledger(self.root)["chain_valid"])
        # Projection and plan_sync agree afterwards: zero further events.
        self.assertEqual(obl.plan_sync(self.root)[0], [])
        self.assertEqual(self.registry()["OBL-LAUNCH-LC0.1"].state, obl.OPEN)

    # -- auto_certify shares the same rule and the same binding ---------------
    def test_auto_certify_uses_the_same_rule_and_alias_binding(self) -> None:
        commit = self.commit_with("work\n\nWork-Unit: LC0.1, LC9.9, W9.8")
        receipt = self.receipt(commit)
        result = obl.auto_certify(self.root, receipt)
        # Declared LC0.1 and canonical-bound P9.9 certify; nothing else may.
        self.assertEqual(
            set(result["certified"]),
            {"OBL-LAUNCH-LC0.1", "OBL-PROGRAM-P9.9"},
        )
        # Bound-but-ineligible is skipped with the shared rule's reason, never forced.
        w98 = next(s for s in result["skipped"]
                   if s["obligation_id"] == "OBL-PROGRAM-W9.8")
        self.assertIn("certification-eligible", w98["reason"])
        self.assertEqual(self.registry()["OBL-PROGRAM-W9.8"].state, obl.OPEN)
        # Idempotent on replay.
        again = obl.auto_certify(self.root, receipt)
        self.assertEqual(again["certified"], [])
        self.assertTrue(any("already" in s["reason"] for s in again["skipped"]))


class RepositoryRegressionTests(unittest.TestCase):
    """Read-only assertions against the real repository (LC0.3 durable state)."""

    def test_sources_declare_the_governed_alias(self) -> None:
        launch = next(s for s in obl.load_sources(REPO_ROOT) if s["path"] == LAUNCH_PLAN)
        self.assertEqual(launch.get("extractors"), ["work-unit-bullet"])
        self.assertEqual(launch.get("aliases"), {"LC4.7": "OBL-PROGRAM-P2.4"})

    def test_production_extraction_maps_lc47_onto_p24(self) -> None:
        citations, missing = obl.extract_all(REPO_ROOT)
        self.assertEqual(missing, [])
        self.assertFalse([c for c in citations if c.obligation_id == "OBL-LAUNCH-LC4.7"],
                         "extract_all must never surface the aliased source id")
        self.assertTrue([c for c in citations
                         if c.obligation_id == "OBL-PROGRAM-P2.4" and c.path == LAUNCH_PLAN],
                        "target must carry the canonical LC4.7 citation")

    def test_ledger_chain_valid_and_in_sync(self) -> None:
        integrity = obl.verify_ledger(REPO_ROOT)
        self.assertTrue(integrity["chain_valid"], integrity["errors"])
        pending, missing = obl.plan_sync(REPO_ROOT)
        self.assertEqual(missing, [])
        self.assertEqual(pending, [], "committed ledger must be in sync with its sources")

    def test_ledger_window_and_namespace_arithmetic(self) -> None:
        events = obl.read_events(REPO_ROOT)
        registry = obl.load_registry(REPO_ROOT)
        # One OPENED per obligation, ever (replay invariant), and the LC0.3
        # batch occupies a fixed append-only window: 140 OPENED + 141 ADDED.
        # LC1.8 appended 7 obligations after this window (L2-L8), so the total
        # LAUNCH-opened count reached 147; the R4 Live Means Live reopen
        # (DEC-2026-0927-01) appended 25 more (LC1.10-LC1.34) -> 172; the R5
        # execution-structure filing (DEC-2026-0930-01) appended 12 more
        # (LC1.36-LC1.47, LC1.35 intentionally skipped) -> 184; the LC1.8
        # truth-drift L9 filing (W1.02, sanctioned plan_sync 2026-10-02)
        # appended 1 more (OBL-LAUNCH-AUDIT-L9) -> 185.
        self.assertEqual(sum(1 for e in events if e["event"] == "OPENED"), len(registry))
        window = events[LC03_EVENTS_START:LC03_EVENTS_START + 281]
        self.assertEqual(len(window), 281)
        counts: dict[str, int] = {}
        for event in window:
            counts[event["event"]] = counts.get(event["event"], 0) + 1
        self.assertEqual(counts, {"OPENED": 140, "CITATION_ADDED": 141})
        launch_opened = [e["obligation_id"] for e in events
                         if e["event"] == "OPENED"
                         and e["obligation_id"].startswith("OBL-LAUNCH-")]
        self.assertEqual(len(launch_opened), 185)

    def test_obligation_launch_lc47_never_existed(self) -> None:
        self.assertNotIn("OBL-LAUNCH-LC4.7", obl.load_registry(REPO_ROOT))
        self.assertFalse([e for e in obl.read_events(REPO_ROOT)
                          if e.get("obligation_id") == "OBL-LAUNCH-LC4.7"],
                         "no ledger event may ever name OBL-LAUNCH-LC4.7")

    def test_p24_carries_historical_and_canonical_lc47_citations(self) -> None:
        obligation = obl.load_registry(REPO_ROOT)["OBL-PROGRAM-P2.4"]
        keys = {key.rsplit("#", 1)[0] for key in obligation.citations}
        self.assertEqual(keys, {PRIORITY_PLAN, LAUNCH_PLAN},
                         "P2.4 must hold exactly its historical citation plus LC4.7")
        events = obl.read_events(REPO_ROOT)
        added = {e["citation_key"].rsplit("#", 1)[0]
                 for e in events
                 if e.get("obligation_id") == "OBL-PROGRAM-P2.4"
                 and e["event"] == "CITATION_ADDED"}
        self.assertEqual(added, {PRIORITY_PLAN, LAUNCH_PLAN})
        opened = [e for e in events
                  if e.get("obligation_id") == "OBL-PROGRAM-P2.4"
                  and e["event"] == "OPENED"]
        self.assertEqual(len(opened), 1,
                         "the alias must not re-open the existing target")

    def test_repository_reconcile_is_clean(self) -> None:
        result = obl.reconcile(REPO_ROOT)
        self.assertEqual(result["canonical_tasks"], 178)
        self.assertEqual(result["existing_mappings"], 1)
        self.assertEqual(result["new_obligations"], 177)
        self.assertEqual(result["partial_overlaps"], 0)
        self.assertEqual(result["unmapped"], [])
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["clean"])

    def test_authorized_work_units_derive_identities_from_the_governed_registry(self) -> None:
        registry = obl.load_registry(REPO_ROOT)
        p24 = obl.authorized_work_units(REPO_ROOT, registry["OBL-PROGRAM-P2.4"])
        self.assertEqual(p24, {"P2.4", "LC4.7"},
                         "own local_id + the one governed alias canonical id")
        self.assertEqual(
            obl.authorized_work_units(REPO_ROOT, registry["OBL-LAUNCH-LC0.3"]),
            {"LC0.3"},
        )
        # Unrelated canonical ids (other reviewed-but-distinct tasks) never bind.
        self.assertNotIn("LC4.6", p24)
        self.assertNotIn("LC8.3", p24)

    def test_closure_contract_eligibility_on_the_real_registry(self) -> None:
        registry = obl.load_registry(REPO_ROOT)
        # Declared canonical work units are eligible via the receipt-gated
        # direct path — without ever projecting as claimed-done.
        for oid in ("OBL-LAUNCH-LC0.3", "OBL-PROGRAM-P2.4"):
            obligation = registry[oid]
            eligible, reason = obligation.certification_eligibility()
            self.assertTrue(eligible, f"{oid}: {reason}")
            # Declared source state is never rewritten to claimed-done...
            self.assertEqual(obligation.source_state, obl.OPEN)
            # ...and the projected state is closure-aware: a legitimate
            # CERTIFIED closure projects as CERTIFIED (never claimed-done),
            # while an unclosed declared unit still projects its OPEN source
            # state. This preserves the invariant rather than hard-coding a
            # snapshot state that legitimately changes once the unit closes.
            if obligation.closure and obligation.closure["type"] == obl.CERTIFIED:
                self.assertEqual(obligation.state, obl.CERTIFIED)
            else:
                self.assertEqual(obligation.state, obl.OPEN)
        # An ordinary open checkbox is not certifiable.
        open_checkbox = next(
            o for o in registry.values()
            if o.kind == "checkbox" and o.source_state == obl.OPEN and not o.closure)
        self.assertFalse(open_checkbox.certification_eligibility()[0])
        # Every existing CERTIFIED closure remains eligible — the reworked
        # rule must never mass-reopen history, and plan_sync stays empty.
        for oid, obligation in registry.items():
            if obligation.closure and obligation.closure["type"] == "CERTIFIED":
                self.assertTrue(obligation.certification_eligibility()[0], oid)
        self.assertEqual(obl.plan_sync(REPO_ROOT)[0], [])


if __name__ == "__main__":
    unittest.main()