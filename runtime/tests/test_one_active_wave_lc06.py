"""LC0.6 regression guards: the one-active-wave invariant cannot be bypassed.

Proves the required proof matrix over the derived wave state and the three real
choke points (commit-msg, push, effect), all dispatching the ONE deterministic
rule ``tools.cosmos_obligations.wave_binding_violation`` (which sits beside —
never instead of — the LC0.4 plan-before-code and LC0.5 scope-freeze rules):

* derivation (``cosmos_obligations.derive_waves`` / ``active_wave``): the active
  wave is a pure function of durable obligation state (the source registry +
  ledger), never prose, a tracker file, a marker, or an agent-selected value —
  so ``LC0.6 certified + LC0.7 open`` keeps ``LC0`` active, all of ``LC0``
  certified advances to ``LC1``, a reopened prior-wave obligation moves the
  derivation back, CERTIFIED/CANCELLED count as resolved, and an alias/mapped
  obligation is counted exactly once (no duplicate wave state).
* commit-msg gate (``cosmos_enforce.check_one_active_wave``): unresolved ``LC0``
  rejects ``LC1`` activation; ``LC1`` unresolved rejects ``LC2`` activation (the
  adversarial skip-ahead case).
* push gate (``cosmos_enforce.check_one_active_wave_push``): a locally bypassed
  later-wave commit is rejected over the pushed range.
* execution-effect boundary (``AuthorizationGateway.authorize_effect``, engine
  level): the direct effect/runtime path cannot activate a later wave — denied
  before any adapter can mutate.

Also proves the kernel exposes one deterministic answer to "what wave is
active?", a fabricated/unknown wave identity fails, and hand-edited (chain-broken)
ledger state fails closed rather than manufacturing advancement.
"""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import cosmos_enforce as enforce
from tools import cosmos_obligations as obl
from tools.cosmos_check_runner import RECEIPT_SCHEMA, seal_receipt

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    AdapterRegistry,
    AdapterResult,
    AuthorizationBlocked,
    AuthorizationGateway,
    DeterministicActorAdapter,
    ExecutionEngine,
    ModelProfile,
    ObjectiveRequest,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.model import ExecutionState


ROOT = Path(__file__).resolve().parents[2]
GRAPH_PATH = ROOT / "fixtures" / "developer" / "graph.json"

ACTOR = "cosmos:actor:lc06"
AUTH = "cosmos:01990000-0002-7000-8000-000000000003"
RESOURCE = "repo:test"

PLAN = "docs/plans/LC-MASTER.md"


def lid(bullet: str) -> str:
    return f"OBL-LAUNCH-{bullet}"


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout.strip()


def try_git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8",
    )


def seed_pass_receipt(root: Path, *, target: str) -> dict:
    """Seal a REAL PASS check receipt into both governed receipt locations.

    LC1.13/R1: replay re-validates EVERY CERTIFIED closure's cited receipt
    (existence in ``.cosmos/receipts/checks`` → ``governance/obligations/receipts``
    → ``verify_receipt`` digest → gate ``PASS`` → cited id/digest), so a fixture
    closure must cite a receipt that actually exists and verifies. The pre-R1
    placeholder id (``chk-0000…0000`` with no file) is mathematically the same
    forgery R1 denies, so the fixture now seeds the genuine artifact instead of
    weakening the kernel. The receipt is sealed with the runner's own
    ``seal_receipt`` and its target is a real committed fixture tree — the same
    shape ``certify()`` accepts.
    """
    body = {
        "schema": RECEIPT_SCHEMA,
        "verdict": "PASS",
        "gate": "ratchet",
        "gate_verdict": "PASS",
        "ratchet": {
            "baseline_receipt_id": None,
            "baseline_commit": None,
            "new_failures": {},
            "fixed": {},
            "reasons": [],
            "verdict": "PASS",
        },
        "target": {"commit": target, "includes_uncommitted": False, "requested": "HEAD"},
        "runner_version": "1.0.0",
        "checks": [{
            "id": "runtime-unittest", "verdict": "PASS",
            "failures": 0, "errors": 0, "tests_run": 1,
        }],
    }
    receipt = seal_receipt(body)
    payload = json.dumps(receipt, sort_keys=True) + "\n"
    for relative in (obl.RECEIPTS_RELATIVE, obl.DURABLE_RECEIPTS_RELATIVE):
        directory = root / relative
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{receipt['receipt_id']}.json").write_text(payload, encoding="utf-8")
    return receipt


def closure_evidence(receipt: dict) -> dict:
    """CERTIFIED-event evidence citing the seeded receipt's TRUE id and digest."""
    rid = receipt["receipt_id"]
    return {
        "type": "check-receipt",
        "receipt_id": rid,
        "receipt_digest": receipt["receipt_digest"],
        "commit": (receipt.get("target") or {}).get("commit"),
        "gate_verdict": "PASS",
        "durable_copy": (obl.DURABLE_RECEIPTS_RELATIVE / f"{rid}.json").as_posix(),
    }


def make_wave_repo(
    root: Path,
    bullets: list[str],
    *,
    aliases: dict[str, str] | None = None,
    certified: tuple[str, ...] = (),
    cancelled: tuple[str, ...] = (),
    pre_open: tuple[tuple[str, str, str], ...] = (),
) -> Path:
    """Governed fixture repository with an LC work-unit spine in a controlled
    state. ``certified``/``cancelled`` are full obligation ids; ``pre_open`` is
    ``(obligation_id, namespace, local_id)`` for alias targets that must exist
    before ``sync`` materializes the aliased canonical ids.
    """
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC0.6 Tests")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", ".lc06-hooks-disabled")

    (root / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (root / PLAN).write_text(
        "\n".join(f"- **{b}** — task {b}" for b in bullets) + "\n", encoding="utf-8",
    )

    obl_dir = root / "governance" / "obligations"
    obl_dir.mkdir(parents=True, exist_ok=True)
    (obl_dir / "sources.json").write_text(json.dumps({
        "schema": "cosmos.obligation-sources/1",
        "description": "LC0.6 fixture registry (test-only).",
        "sources": [{
            "namespace": "LAUNCH", "path": PLAN,
            "extractors": ["work-unit-bullet"], "aliases": aliases or {},
        }],
    }, indent=2) + "\n", encoding="utf-8")

    policy = root / "governance" / "policy"
    policy.mkdir(parents=True, exist_ok=True)
    (policy / "scope-freeze.json").write_text(json.dumps({
        "schema": "cosmos.scope-freeze/1", "freeze": {"active": True},
        "programme_plans": [PLAN], "repair_exceptions": [],
    }, indent=2) + "\n", encoding="utf-8")

    t0 = "2026-09-23T00:00:00Z"
    if pre_open:
        obl._append_events(root, [
            {"event": "OPENED", "ts": t0, "obligation_id": oid,
             "namespace": ns, "local_id": local, "kind": "work-unit"}
            for oid, ns, local in pre_open
        ])
    obl.sync(root)  # materialize LC obligations with 'declared' citations

    # The fixture's committed tree first: it is what the seeded receipt target binds to.
    git(root, "add", "-A")
    git(root, "commit", "-m", "chore: LC0.6 fixture repository")

    closures = []
    if certified:
        # LC1.13/R1: replay re-validates every CERTIFIED closure's cited receipt,
        # so certification cites a receipt that really exists, digests correctly
        # and is PASS-gated — never the pre-R1 placeholder id with no file.
        evidence = closure_evidence(
            seed_pass_receipt(root, target=git(root, "rev-parse", "HEAD"))
        )
        for oid in certified:
            closures.append({"event": "CERTIFIED", "ts": t0, "obligation_id": oid,
                             "evidence": dict(evidence)})
    for oid in cancelled:
        closures.append({"event": "CANCELLED", "ts": t0, "obligation_id": oid,
                         "evidence": {"type": "decision", "decision": "governance/decisions/DEC-2026-0923-99.md"}})
    if closures:
        obl._append_events(root, closures)
        git(root, "add", "-A")
        git(root, "commit", "-m", "chore: LC0.6 fixture closures")
    return root


def derive(root: Path) -> dict:
    return obl.derive_waves(root)


class WaveDerivationTests(unittest.TestCase):
    """The active wave is derived from durable obligation state."""

    def test_all_lc0_certified_derives_lc1(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-derive-") as tmp:
            root = make_wave_repo(
                Path(tmp) / "repo",
                ["LC0.1", "LC0.2", "LC0.3", "LC1.1", "LC1.2"],
                certified=(lid("LC0.1"), lid("LC0.2"), lid("LC0.3")),
            )
            d = derive(root)
            self.assertEqual(d["active_wave"], "LC1")
            self.assertEqual(d["waves"]["0"]["unresolved"], [])
            self.assertEqual(d["waves"]["1"]["unresolved"], ["LC1.1", "LC1.2"])

    def test_lc06_certified_but_lc07_open_keeps_lc0_active(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-derive-") as tmp:
            root = make_wave_repo(
                Path(tmp) / "repo",
                ["LC0.6", "LC0.7", "LC1.1"],
                certified=(lid("LC0.6"),),
            )
            d = derive(root)
            self.assertEqual(d["active_wave"], "LC0")
            self.assertEqual(d["waves"]["0"]["unresolved"], ["LC0.7"])
            self.assertEqual(d["waves"]["0"]["resolved"], 1)

    def test_certified_and_cancelled_count_as_resolved(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-derive-") as tmp:
            root = make_wave_repo(
                Path(tmp) / "repo",
                ["LC0.1", "LC0.2", "LC0.3", "LC1.1"],
                certified=(lid("LC0.1"),),
                cancelled=(lid("LC0.2"),),
            )
            d = derive(root)
            # LC0.1 CERTIFIED + LC0.2 CANCELLED are resolved; only LC0.3 open.
            self.assertEqual(d["waves"]["0"]["resolved"], 2)
            self.assertEqual(d["waves"]["0"]["unresolved"], ["LC0.3"])
            self.assertEqual(d["active_wave"], "LC0")

    def test_reopen_prior_wave_moves_active_back(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-derive-") as tmp:
            root = make_wave_repo(
                Path(tmp) / "repo",
                ["LC0.1", "LC0.2", "LC1.1"],
                certified=(lid("LC0.1"), lid("LC0.2")),
            )
            self.assertEqual(derive(root)["active_wave"], "LC1")
            # Reopen a prior-wave obligation: the derivation must move back to LC0.
            obl._append_events(root, [
                {"event": "REOPENED", "ts": "2026-09-23T00:02:00Z", "obligation_id": lid("LC0.1"),
                 "reason": "sources no longer certification-eligible"},
            ])
            d = derive(root)
            self.assertEqual(d["active_wave"], "LC0")
            self.assertEqual(d["waves"]["0"]["unresolved"], ["LC0.1"])

    def test_alias_does_not_duplicate_wave_state(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-derive-") as tmp:
            root = make_wave_repo(
                Path(tmp) / "repo",
                ["LC4.1", "LC4.7"],
                aliases={"LC4.7": "OBL-PROGRAM-P2.4"},
                pre_open=(("OBL-PROGRAM-P2.4", "PROGRAM", "P2.4"),),
            )
            d = derive(root)
            # LC4.7 is aliased to OBL-PROGRAM-P2.4: counted exactly once (2 tasks
            # total: LC4.1 + LC4.7), never duplicated as LC4.7 *and* P2.4.
            self.assertEqual(d["waves"]["4"]["total"], 2)
            self.assertEqual(sorted(d["waves"]["4"]["unresolved"]), ["LC4.1", "LC4.7"])
            self.assertEqual(d["active_wave"], "LC4")

            # The alias resolves to the *target* obligation's state: certify the
            # target and LC4.7 alone becomes resolved (still counted once).
            # R1: cite a receipt that really exists (sealed over the fixture tree).
            evidence = closure_evidence(
                seed_pass_receipt(root, target=git(root, "rev-parse", "HEAD"))
            )
            obl._append_events(root, [
                {"event": "CERTIFIED", "ts": "2026-09-23T00:03:00Z", "obligation_id": "OBL-PROGRAM-P2.4",
                 "evidence": evidence},
            ])
            d2 = derive(root)
            self.assertEqual(d2["waves"]["4"]["total"], 2)
            self.assertEqual(d2["waves"]["4"]["unresolved"], ["LC4.1"])
            self.assertEqual(d2["waves"]["4"]["resolved"], 1)

    def test_manual_tracker_edits_cannot_manufacture_advancement(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-derive-") as tmp:
            root = make_wave_repo(Path(tmp) / "repo", ["LC0.1", "LC1.1"])
            before = derive(root)
            self.assertEqual(before["active_wave"], "LC0")

            # Hand-edit a tracker / status marker claiming advancement, and
            # rewrite plan prose — none of it is authoritative obligation state.
            (root / "docs" / "TRACKER.md").write_text(
                "Active wave: LC1\nLC0: COMPLETE\nNext: skip to LC2\n", encoding="utf-8",
            )
            (root / PLAN).write_text(
                "- **LC0.1** — task LC0.1 DONE COMPLETE ADVANCED\n- **LC1.1** — task LC1.1\n",
                encoding="utf-8",
            )
            after = derive(root)
            self.assertEqual(after["active_wave"], "LC0", "prose/tracker edits must not advance the wave")

    def test_hand_edited_ledger_state_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-derive-") as tmp:
            root = make_wave_repo(Path(tmp) / "repo", ["LC0.1", "LC1.1"])
            ledger = obl.ledger_path(root)
            # Forge a CERTIFIED closure for LC0.1 by hand — breaking the hash chain.
            forged = {
                "schema": "cosmos.obligation-event/1", "event": "CERTIFIED",
                "ts": "2026-09-23T00:04:00Z", "obligation_id": lid("LC0.1"),
                "evidence": {"type": "check-receipt", "receipt_id": "chk-" + "0" * 20, "gate_verdict": "PASS"},
            }
            with open(ledger, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(forged, sort_keys=True) + "\n")
            with self.assertRaises(obl.ObligationError):
                obl.load_registry(root)
            with self.assertRaises(obl.ObligationError):
                derive(root)
            # ...and the binding rule fails closed rather than silently advancing.
            violation = obl.wave_binding_violation(
                root, message="feat\n\nWork-Unit: LC1.1\n", changed_paths=["tools/x.py"],
            )
            self.assertIsNotNone(violation)
            self.assertIn("fail-closed", violation)


class LiveWaveStateTests(unittest.TestCase):
    """The kernel exposes one deterministic answer from live durable state."""

    def test_live_canonical_derives_active_wave_lc0(self):
        """The live canonical derivation satisfies state-independent invariants.

        Deliberately does NOT hard-code any task id or the active-wave value —
        both legitimately change as tasks are certified (snapshot assertions of
        that shape went stale when a task was correctly certified). Exact
        transitions (LC0 all-certified -> LC1; LC0.6 certified + LC0.7 open ->
        LC0; LC1 unresolved -> LC2 denied) remain proven by the controlled
        fixtures in ``WaveDerivationTests`` / ``WaveBindingRuleTests``; this live
        test proves the derivation's own invariants hold on real state.
        """
        active = obl.active_wave(ROOT)
        derived = derive(ROOT)
        # (1) The one-answer API and the full derivation agree.
        self.assertEqual(active, derived["active_wave"])
        active_index = derived["active_index"]
        if active_index is None:
            # No unresolved work anywhere: only agreement + determinism apply.
            self.assertIsNone(active)
        else:
            # (2) active_wave == f"LC{active_index}" whenever an index exists.
            self.assertEqual(active, f"LC{active_index}")
            # (3) The active wave has at least one unresolved obligation.
            self.assertTrue(
                derived["waves"][str(active_index)]["unresolved"],
                "the active wave must have at least one unresolved obligation",
            )
            # (4) Every earlier wave has zero unresolved obligations.
            for idx_str, wave in derived["waves"].items():
                if int(idx_str) < active_index:
                    self.assertEqual(
                        wave["unresolved"], [],
                        f"wave LC{idx_str} precedes the active wave yet is unresolved",
                    )
        # (5) Repeated derivation is deterministic.
        self.assertEqual(derive(ROOT), derive(ROOT))
        self.assertEqual(obl.active_wave(ROOT), active)

    def test_kernel_exposes_one_deterministic_answer(self):
        first = obl.active_wave(ROOT)
        second = obl.active_wave(ROOT)
        self.assertEqual(first, second)
        # The one-answer API agrees with the full derivation — state-independent
        # (no hard-coded wave value that legitimately advances over time).
        self.assertEqual(first, derive(ROOT)["active_wave"])
        # derive_waves is a pure projection: two calls are byte-identical.
        self.assertEqual(derive(ROOT), derive(ROOT))


class WaveBindingRuleTests(unittest.TestCase):
    """The one deterministic wave-binding rule at the binding boundary."""

    def _repo(self, tmp, *args, **kwargs) -> Path:
        return make_wave_repo(Path(tmp) / "repo", *args, **kwargs)

    def test_lc1_activation_denied_while_lc0_unresolved(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-bind-") as tmp:
            root = self._repo(tmp, ["LC0.1", "LC1.1"])
            violation = obl.wave_binding_violation(
                root,
                message=f"feat\n\nPlan: {PLAN}\nWork-Unit: LC1.1\n",
                changed_paths=["tools/next.py"],
            )
            self.assertIsNotNone(violation)
            self.assertIn("attempted LC1 activation while LC0 is open", violation)

    def test_lc2_activation_denied_while_lc1_open(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-bind-") as tmp:
            # LC0 fully closed -> active LC1; skip-ahead to LC2 must fail.
            root = self._repo(tmp, ["LC0.1", "LC1.1", "LC1.2", "LC2.1"],
                              certified=(lid("LC0.1"),))
            violation = obl.wave_binding_violation(
                root,
                message=f"feat\n\nPlan: {PLAN}\nWork-Unit: LC2.1\n",
                changed_paths=["tools/skip.py"],
            )
            self.assertIsNotNone(violation)
            self.assertIn("attempted LC2 activation while LC1 is open", violation)

    def test_skip_lc1_directly_to_lc2_denied(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-bind-") as tmp:
            root = self._repo(tmp, ["LC0.1", "LC1.1", "LC2.1"],
                              certified=(lid("LC0.1"),))
            # Adversarial: skip LC1 entirely and try to bind LC2 work.
            violation = obl.wave_binding_violation(
                root,
                message=f"feat\n\nPlan: {PLAN}\nWork-Unit: LC2.1\n",
                changed_paths=["tools/skip.py"],
            )
            self.assertIsNotNone(violation)
            self.assertIn("attempted LC2 activation while LC1 is open", violation)
            self.assertIn("LC1.1", violation)

    def test_current_wave_binding_allowed(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-bind-") as tmp:
            root = self._repo(tmp, ["LC0.1", "LC0.2", "LC1.1"])
            violation = obl.wave_binding_violation(
                root,
                message=f"feat\n\nPlan: {PLAN}\nWork-Unit: LC0.2\n",
                changed_paths=["tools/this.py"],
            )
            self.assertIsNone(violation)

    def test_fabricated_wave_identity_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-bind-") as tmp:
            root = self._repo(tmp, ["LC0.1", "LC1.1"])
            violation = obl.wave_binding_violation(
                root,
                message=f"feat\n\nPlan: {PLAN}\nWork-Unit: LC99.1\n",
                changed_paths=["tools/phantom.py"],
            )
            self.assertIsNotNone(violation)
            self.assertIn("attempted LC99 activation while LC0 is open", violation)

    def test_cross_programme_unit_is_not_a_wave_activation(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-bind-") as tmp:
            root = self._repo(tmp, ["LC0.1", "LC1.1"])
            # A non-LC work-unit id is not a wave activation (plan/scope own it).
            violation = obl.wave_binding_violation(
                root,
                message="feat\n\nPlan: other.md\nWork-Unit: P2.4\n",
                changed_paths=["tools/x.py"],
            )
            self.assertIsNone(violation)

    def test_docs_non_implementation_not_gated(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-bind-") as tmp:
            root = self._repo(tmp, ["LC0.1", "LC1.1"])
            violation = obl.wave_binding_violation(
                root,
                message=f"docs\n\nPlan: {PLAN}\nWork-Unit: LC1.1\n",
                changed_paths=["docs/notes.md"],
            )
            self.assertIsNone(violation)


class WaveEnforcementTests(unittest.TestCase):
    """The rule is enforced at the real commit and push boundaries."""

    def _repo(self, tmp) -> Path:
        root = make_wave_repo(Path(tmp) / "repo", ["LC0.1", "LC1.1"])
        return root

    def test_commit_msg_gate_denies_later_wave(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-msg-") as tmp:
            root = self._repo(tmp)
            (root / "tools").mkdir(parents=True, exist_ok=True)
            (root / "tools" / "next.py").write_text("x = 1\n", encoding="utf-8")
            git(root, "add", "-A")
            ok, name, detail = enforce.check_one_active_wave(
                root, f"feat: later wave\n\nPlan: {PLAN}\nWork-Unit: LC1.1\n",
            )
            self.assertFalse(ok)
            self.assertEqual(name, "one-active-wave")
            self.assertIn("attempted LC1 activation while LC0 is open", detail)

    def test_push_gate_denies_locally_bypassed_later_wave_commit(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-push-") as tmp:
            root = self._repo(tmp)
            origin = Path(tmp) / "origin.git"
            origin.mkdir(parents=True, exist_ok=True)
            git(origin, "init", "--bare")
            git(root, "remote", "add", "origin", str(origin))
            git(root, "push", "-u", "origin", "main")

            (root / "tools").mkdir(parents=True, exist_ok=True)
            (root / "tools" / "skip.py").write_text("y = 1\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "--no-verify", "-m", "feat: smuggled later wave\n\nPlan: " + PLAN + "\nWork-Unit: LC1.1\n")
            sha = git(root, "rev-parse", "HEAD")

            with patch.dict(os.environ, {
                "GITHUB_EVENT_NAME": "", "GITHUB_EVENT_BEFORE": "",
                "GITHUB_EVENT_PATH": "", "GITHUB_BASE_REF": "",
            }, clear=False):
                ok, name, detail = enforce.check_one_active_wave_push(root)
            self.assertFalse(ok)
            self.assertIn(sha[:12], detail)
            self.assertIn("attempted LC1 activation while LC0 is open", detail)

    def test_push_gate_accepts_current_wave_commit(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lc06-push-") as tmp:
            root = self._repo(tmp)
            origin = Path(tmp) / "origin.git"
            origin.mkdir(parents=True, exist_ok=True)
            git(origin, "init", "--bare")
            git(root, "remote", "add", "origin", str(origin))
            git(root, "push", "-u", "origin", "main")

            (root / "tools").mkdir(parents=True, exist_ok=True)
            (root / "tools" / "here.py").write_text("z = 1\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "--no-verify", "-m", "feat: current wave\n\nPlan: " + PLAN + "\nWork-Unit: LC0.1\n")
            with patch.dict(os.environ, {
                "GITHUB_EVENT_NAME": "", "GITHUB_EVENT_BEFORE": "",
                "GITHUB_EVENT_PATH": "", "GITHUB_BASE_REF": "",
            }, clear=False):
                ok, name, detail = enforce.check_one_active_wave_push(root)
            self.assertTrue(ok, detail)
            self.assertIn("within the active wave", detail)


class EffectWaveGateTests(unittest.TestCase):
    """The direct effect/runtime path cannot activate a later wave."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_wave_repo(Path(self._tmp.name) / "repo", ["LC0.1", "LC1.1"])
        self.services = build_services(RuntimeConfig(
            database_path=Path(self._tmp.name) / "runtime.sqlite3",
            environment_ref="cosmos:lc06",
        ))
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="Prove one-active-wave at the effect boundary.",
            requester_ref=ACTOR, execution_actor_ref=ACTOR,
            environment_ref="cosmos:lc06", idempotency_key="lc06-effect",
        ))
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.services.store.transition_episode(
            episode.episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED,
        )
        self.services.store.transition_episode(
            episode.episode_id, ExecutionState.READY, expected_state=ExecutionState.PREPARING,
        )
        self.state = {
            "policy_revision": "policy:1",
            "capabilities": [{
                "capability_id": "cap:write", "grantee_refs": [ACTOR],
                "action": "repository.write", "decision": "allow",
                "resources": [RESOURCE], "constraints": {},
                "task_ref": self.intake.task.task_ref,
            }],
            "approvals": [], "delegations": [],
        }
        self.gateway = AuthorizationGateway(self.services, lambda _: self.state, repo_root=self.root)

    def attempt(self, parameters: dict):
        return self.gateway.new_attempt(
            episode_id=self.intake.episode_id, action="repository.write",
            resource_ref=RESOURCE, parameters=parameters,
        )

    def test_effect_path_later_wave_denied_before_mutation(self):
        with self.assertRaises(AuthorizationBlocked) as caught:
            self.gateway.authorize_effect(self.attempt({
                "path": "tools/next.py", "content": "x = 1\n",
                "plan": PLAN, "work_unit": "LC1.1",
            }))
        reason = caught.exception.decision.reason
        self.assertTrue(reason.startswith("active_wave:"), reason)
        self.assertIn("attempted LC1 activation while LC0 is open", reason)
        events = self.services.store.list_events(self.intake.episode_id)
        denials = [
            e for e in events
            if e.event_type == "runtime.authorization.decision"
            and str(e.payload["decision"]["reason"]).startswith("active_wave:")
        ]
        self.assertEqual(len(denials), 1)
        self.assertFalse((self.root / "tools" / "next.py").exists())

    def test_effect_path_current_wave_allowed(self):
        authorized = self.gateway.authorize_effect(self.attempt({
            "path": "tools/here.py", "content": "z = 1\n",
            "plan": PLAN, "work_unit": "LC0.1",
        }))
        self.assertEqual(authorized.decision.result, "allow")


if __name__ == "__main__":
    unittest.main()
