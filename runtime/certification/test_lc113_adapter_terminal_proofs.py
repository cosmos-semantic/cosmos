"""LC1.13 — rule 8's attested terminal-proof path (DEC-2026-0929-01 §1).

Focused, non-self-certifying proofs for the ONLY rule-8 amendment (LP16,
operator-authorized): an ADAPTER support-scope member's ``scope proven``
verdict is satisfied by EITHER genuine host-consumption proof in the
attestation (unchanged) OR a valid execution-grade terminal-proof artifact
validated member-by-member by ``cosmos_obligations._terminal_proven_members``.

Positive proofs:

* the four committed terminal-proof artifacts validate against the committed
  LC1.34 eligibility recensus and prove exactly the 14
  ``EXECUTION_TERMINAL``/``EXECUTION_CONSUMED`` rows, member by member;
* rule 8 accepts a terminal-proven member end to end through ``certify()``.

Operator-mandated negatives — none may satisfy ``scope proven``:

* no artifact at all; an operator decision without the required artifact;
* invalid artifact (wrong schema, altered proof bar, malformed JSON, a
  timestamp predating the decision) and stale/tampered artifact (uncommitted
  file, locally modified file, a re-hashed file digest that no longer
  matches);
* wrong adapter identity (row names another adapter; gap_reason copied from
  another adapter; a family member's row never proves a different member);
* family / renderer / configuration / static / documentary / decision labels;
* ``OPEN_AUTH_BLOCKED`` rows — the five auth-blocked members stay open.

The BLOCKED finding is asserted, not excepted: with every provable member
proven, rule 8 still denies LC1.25–31 scope on exactly the five
auth-blocked members.

Run: ``python -m unittest runtime.tests.test_lc113_adapter_terminal_proofs -v``
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_levels_of_done as lod
from tools import cosmos_obligations as obl
from runtime.certification.test_live_certification_k3 import (
    DEFAULT_REQUIREMENTS,
    LiveCertificationBase,
    _git as fixture_git,
    fake_invalidation,
    fake_levels,
    fake_live,
    kernel_stubs,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

TERMINAL_PROOFS_DIR = REPO_ROOT / obl.TERMINAL_PROOFS_RELATIVE
RECENSUS_PATH = REPO_ROOT / obl.ADAPTER_GAP_RECENSUS_RELATIVE

# The 19 rows of DEC-2026-0929-01 §1: 14 may close on execution-grade
# terminal proof, 5 are OPEN_AUTH_BLOCKED and never scope-proven without
# genuine consumption proof.
EXECUTION_FOURTEEN = frozenset({
    "codex-cli", "opencode", "goose", "jetbrains-ai", "cody-jetbrains",
    "codeium-jetbrains", "tabnine", "continue-jetbrains", "eclipse-ai",
    "github-codespaces", "swe-bench", "autogpt", "metagpt", "chatdev",
})
OPEN_AUTH_BLOCKED_FIVE = frozenset({"amp", "devin", "gemini-styleguide", "gitpod", "replit-agent"})

NON_QUALIFYING_LABELS = (
    "FAMILY_PASSED", "RENDERER_OK", "CONFIG_PRESENT", "STATIC_INSPECTION",
    "DOCUMENTARY", "OPERATOR_DECISION",
)


def _canonical_gaps() -> dict[str, str]:
    data = json.loads(RECENSUS_PATH.read_text(encoding="utf-8"))
    return {row["id"]: row["gap_reason"] for row in data["adapter_dim6_rows"]}


def _make_row(adapter: str, gap: str, classification: str = "EXECUTION_TERMINAL", **overrides) -> dict:
    row = {
        "adapter": adapter,
        "family": "core-cli",
        "classification": classification,
        "gap_reason": gap,
        "executions": [{"command": "host surface run", "rc": 0}],
        "observed_outcome": "the doorway was not consumed on the executed surface",
        "receipt": {"evidence_digest": "ab" * 32},
    }
    row.update(overrides)
    return row


def _make_artifact(rows: list[dict], **overrides) -> dict:
    artifact = {
        "schema": obl.TERMINAL_PROOF_SCHEMA,
        "title": "synthetic terminal proof (test fixture)",
        "plan": obl.TERMINAL_PROOF_PLAN,
        "work_unit": "LC1.25",
        "generated_at": "2026-09-29T10:00:00Z",
        "proof_bar": obl.TERMINAL_PROOF_PROOF_BAR,
        "rows": rows,
    }
    artifact.update(overrides)
    return artifact


def _make_recensus(gaps: dict[str, str]) -> dict:
    return {
        "schema": "cosmos.eligibility-recensus/1",
        "adapter_dim6_rows": [
            {"id": identifier, "family": "core-cli", "gap_reason": gap}
            for identifier, gap in gaps.items()
        ],
    }


class TerminalProofLoaderTests(unittest.TestCase):
    """``_terminal_proven_members``: member-specific, fail-closed on every axis."""

    # --- positive: the real committed evidence, read-only -------------------
    def test_committed_artifacts_prove_exactly_the_execution_rows(self) -> None:
        proven = obl._terminal_proven_members(REPO_ROOT, lod.ADAPTER_SCOPE)
        self.assertEqual(proven, EXECUTION_FOURTEEN)
        self.assertEqual(proven & OPEN_AUTH_BLOCKED_FIVE, frozenset(),
                         "OPEN_AUTH_BLOCKED rows must never satisfy rule 8")
        self.assertEqual(len(lod.ADAPTER_SCOPE), 57, "canonical adapter scope must stay exactly 57")

    def test_member_without_any_artifact_row_is_not_proven(self) -> None:
        # claude-code is in the 57 but has no terminal-proof row: no artifact
        # for THIS member means no proof for this member (no family inference).
        self.assertNotIn("claude-code", EXECUTION_FOURTEEN)
        proven = obl._terminal_proven_members(REPO_ROOT, {"claude-code"})
        self.assertEqual(proven, frozenset())

    # --- fixture: a synthetic committed evidence tree ------------------------
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="lc113-terminal-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fixture_git(self.root, "init", "-q")
        self.gaps = {
            "codex-cli": "canonical gap for codex-cli",
            "opencode": "canonical gap for opencode",
            "amp": "canonical gap for amp",
        }
        self.write_json(obl.ADAPTER_GAP_RECENSUS_RELATIVE, _make_recensus(self.gaps))

    # -- helpers ------------------------------------------------------------
    def write_json(self, rel: Path, data, *, commit: bool = True) -> Path:
        return self.write_text(rel, json.dumps(data, indent=2), commit=commit)

    def write_text(self, rel: Path, text: str, *, commit: bool = True) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if commit:
            fixture_git(self.root, "add", "-A")
            fixture_git(self.root, "commit", "-q", "-m", f"fixture evidence {rel}")
        return path

    def install_artifact(self, data, name: str = "proof.json", *, commit: bool = True) -> Path:
        return self.write_json(obl.TERMINAL_PROOFS_RELATIVE / name, data, commit=commit)

    def proven(self, allowed=("codex-cli", "opencode", "amp")) -> set[str]:
        return set(obl._terminal_proven_members(self.root, allowed))

    def assertMemberFails(self, data, allowed=("codex-cli",), **kwargs) -> None:
        self.install_artifact(data, **kwargs)
        self.assertEqual(self.proven(allowed), frozenset())

    # -- positive control ----------------------------------------------------
    def test_valid_artifact_proves_its_member(self) -> None:
        self.install_artifact(_make_artifact([_make_row("codex-cli", self.gaps["codex-cli"])]))
        self.assertEqual(self.proven(), {"codex-cli"})

    def test_elaborated_gap_retaining_the_canonical_opening_qualifies(self) -> None:
        # The three A7 rows elaborate the canonical gap (they do not copy it
        # verbatim) but retain its opening clause — that shape must qualify.
        elaborated = "dim6 GAP (pre-terminal): " + self.gaps["codex-cli"] + " — expanded with execution notes"
        self.install_artifact(_make_artifact([_make_row("codex-cli", elaborated)]))
        self.assertEqual(self.proven(), {"codex-cli"})

    def test_executed_consumed_classification_qualifies(self) -> None:
        self.install_artifact(_make_artifact(
            [_make_row("codex-cli", self.gaps["codex-cli"], classification="EXECUTION_CONSUMED")]))
        self.assertEqual(self.proven(), {"codex-cli"})

    # -- missing evidence ----------------------------------------------------
    def test_missing_artifact_fails_closed(self) -> None:
        self.assertEqual(self.proven(), frozenset(), "no artifact at all must prove nothing")

    def test_missing_consistency_source_fails_closed(self) -> None:
        # Artifact present, canonical recensus absent: identity consistency
        # cannot be established, so nothing may close.
        (self.root / obl.ADAPTER_GAP_RECENSUS_RELATIVE).unlink()
        fixture_git(self.root, "add", "-A")
        fixture_git(self.root, "commit", "-q", "-m", "drop recensus")
        self.install_artifact(_make_artifact([_make_row("codex-cli", self.gaps["codex-cli"])]))
        self.assertEqual(self.proven(), frozenset())

    def test_operator_decision_without_the_required_artifact_fails(self) -> None:
        decision = REPO_ROOT / "governance/decisions/DEC-2026-0929-01-LC1-CLOSURE-RULINGS.md"
        self.write_text(Path("governance/decisions/DEC-2026-0929-01-LC1-CLOSURE-RULINGS.md"),
                        decision.read_text(encoding="utf-8"))
        self.assertEqual(self.proven(), frozenset(),
                         "an operator decision record without the artifact must never satisfy rule 8")

    def test_uncommitted_artifact_never_authenticates(self) -> None:
        self.install_artifact(_make_artifact([_make_row("codex-cli", self.gaps["codex-cli"])]),
                               commit=False)
        self.assertEqual(self.proven(), frozenset())

    def test_locally_modified_artifact_fails(self) -> None:
        path = self.install_artifact(_make_artifact([_make_row("codex-cli", self.gaps["codex-cli"])]))
        self.assertEqual(self.proven(), {"codex-cli"})
        # A local edit on top of the committed evidence (never recommitted):
        # the artifact differs from HEAD, so it cannot authenticate.
        path.write_text("{}", encoding="utf-8")
        self.assertEqual(self.proven(), frozenset())

    def test_malformed_json_fails(self) -> None:
        self.write_text(obl.TERMINAL_PROOFS_RELATIVE / "proof.json", "{not json")
        self.assertEqual(self.proven(), frozenset())

    # -- invalid artifacts ----------------------------------------------------
    def test_wrong_schema_fails(self) -> None:
        self.assertMemberFails(_make_artifact(
            [_make_row("codex-cli", self.gaps["codex-cli"])], schema="cosmos.adapter-terminal-proof/0"))

    def test_altered_proof_bar_fails(self) -> None:
        self.assertMemberFails(_make_artifact(
            [_make_row("codex-cli", self.gaps["codex-cli"])],
            proof_bar="Renderer success is fine."))

    def test_missing_proof_bar_fails(self) -> None:
        artifact = _make_artifact([_make_row("codex-cli", self.gaps["codex-cli"])])
        artifact.pop("proof_bar")
        self.assertMemberFails(artifact)

    def test_artifact_predating_the_decision_is_stale(self) -> None:
        self.assertMemberFails(_make_artifact(
            [_make_row("codex-cli", self.gaps["codex-cli"])], generated_at="2026-09-28T23:59:59Z"))

    def test_artifact_from_a_foreign_plan_or_work_unit_fails(self) -> None:
        self.assertMemberFails(_make_artifact(
            [_make_row("codex-cli", self.gaps["codex-cli"])], plan="docs/OTHER-PLAN.md"))
        self.assertMemberFails(_make_artifact(
            [_make_row("codex-cli", self.gaps["codex-cli"])], work_unit="LC1.99"))

    # -- classification gate --------------------------------------------------
    def test_open_auth_blocked_row_never_qualifies(self) -> None:
        self.install_artifact(_make_artifact(
            [_make_row("amp", self.gaps["amp"], classification="OPEN_AUTH_BLOCKED")]))
        self.assertEqual(self.proven(("amp",)), frozenset())

    def test_family_renderer_config_static_and_decision_labels_never_qualify(self) -> None:
        for label in NON_QUALIFYING_LABELS:
            with self.subTest(classification=label):
                artifact = _make_artifact(
                    [_make_row("codex-cli", self.gaps["codex-cli"], classification=label)])
                self.install_artifact(artifact, name=f"proof-{label.lower()}.json")
                self.assertEqual(self.proven(), frozenset(),
                                 f"classification {label!r} must never satisfy scope proven")

    # -- identity consistency --------------------------------------------------
    def test_wrong_adapter_identity_in_the_row_fails(self) -> None:
        # The row names opencode, so it can never prove codex-cli (even though
        # both are core-cli family members).
        self.install_artifact(_make_artifact([_make_row("opencode", self.gaps["opencode"])]))
        self.assertEqual(self.proven(("codex-cli", "opencode")), {"opencode"})

    def test_gap_reason_copied_from_another_adapter_fails(self) -> None:
        self.install_artifact(_make_artifact([_make_row("codex-cli", self.gaps["opencode"])]))
        self.assertEqual(self.proven(), frozenset())

    def test_missing_execution_record_fails(self) -> None:
        row = _make_row("codex-cli", self.gaps["codex-cli"])
        row.pop("executions")
        self.assertMemberFails(_make_artifact([row]))

    def test_missing_embedded_digest_fails(self) -> None:
        row = _make_row("codex-cli", self.gaps["codex-cli"])
        row.pop("receipt")
        self.assertMemberFails(_make_artifact([row]))

    def test_missing_observed_outcome_fails(self) -> None:
        row = _make_row("codex-cli", self.gaps["codex-cli"])
        row.pop("observed_outcome")
        self.assertMemberFails(_make_artifact([row]))

    # -- digest re-hash ---------------------------------------------------------
    def test_resolvable_file_digest_mismatch_fails_the_whole_artifact(self) -> None:
        self.write_text(Path("docs/CAPABILITIES.md"), "# capabilities\n")
        artifact = _make_artifact(
            [_make_row("codex-cli", self.gaps["codex-cli"]), _make_row("opencode", self.gaps["opencode"])])
        artifact["tamper_probe"] = {"file": "docs/CAPABILITIES.md", "sha256": "0" * 64}
        self.assertMemberFails(artifact, allowed=("codex-cli", "opencode"))

    def test_resolvable_file_digest_rehashed_exactly_passes(self) -> None:
        import hashlib
        target = self.write_text(Path("docs/CAPABILITIES.md"), "# capabilities\n")
        artifact = _make_artifact([_make_row("codex-cli", self.gaps["codex-cli"])])
        artifact["tamper_probe"] = {
            "file": "docs/CAPABILITIES.md",
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        }
        self.install_artifact(artifact)
        self.assertEqual(self.proven(), {"codex-cli"},
                         "a resolvable embedded digest must be re-hashed and accepted when it matches")


class Rule8EndToEndTests(LiveCertificationBase):
    """Rule 8 through the real ``certify()`` path with K1/K2/K4 injected fakes."""

    def adapter_levels(self, requirements: dict) -> object:
        module = fake_levels("operational", requirements)
        module.ADAPTER_SCOPE = list(lod.ADAPTER_SCOPE)
        return module

    def requirements(self, members) -> dict:
        return dict(DEFAULT_REQUIREMENTS, requires_auto_trigger=False, support_scope=list(members))

    def install_real_evidence(self) -> None:
        rels = [obl.ADAPTER_GAP_RECENSUS_RELATIVE]
        rels += [obl.TERMINAL_PROOFS_RELATIVE / p.name
                 for p in sorted(TERMINAL_PROOFS_DIR.iterdir()) if p.is_file()]
        for rel in rels:
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_ROOT / rel, dst)
        fixture_git(self.root, "add", "-A")
        fixture_git(self.root, "commit", "-q", "-m", "install committed terminal-proof evidence")

    def certify_with(self, requirements: dict, **attestation_overrides) -> dict:
        commit = self.commit_impl()
        receipt = self.receipt(commit)
        self.write_attestation(commit, **attestation_overrides)
        with kernel_stubs(levels=self.adapter_levels(requirements),
                          live=fake_live(), invalidation=fake_invalidation()):
            return obl.certify(self.root, self.OID, receipt)

    def deny_with(self, requirements: dict, **attestation_overrides) -> str:
        with self.assertRaises(obl.ObligationError) as ctx:
            self.certify_with(requirements, **attestation_overrides)
        self.assertDenied(ctx.exception, "CERTIFICATION DENIED")
        return str(ctx.exception)

    def test_terminal_proof_satisfies_rule8_end_to_end(self) -> None:
        self.install_real_evidence()
        result = self.certify_with(
            self.requirements(["codex-cli"]),
            support_scope={"codex-cli": {"status": "FAIL"}},
        )
        self.assertEqual(result["state"], obl.CERTIFIED)
        self.assertTrue(self.certified_events())
        self.assertEqual(
            result["evidence"]["live_attestation"]["support_scope"], ["codex-cli"])

    def test_missing_artifact_still_denies(self) -> None:
        reason = self.deny_with(
            self.requirements(["codex-cli"]),
            support_scope={"codex-cli": {"status": "FAIL"}},
        )
        self.assertIn("support scope member 'codex-cli' not proven", reason)
        self.assertEqual(self.certified_events(), [])

    def test_open_auth_blocked_member_still_denies(self) -> None:
        self.install_real_evidence()
        reason = self.deny_with(
            self.requirements(["amp"]),
            support_scope={"amp": {"status": "FAIL"}},
        )
        self.assertIn("support scope member 'amp' not proven", reason)
        self.assertIn("amp", OPEN_AUTH_BLOCKED_FIVE)

    def test_family_verdict_alone_never_proves_a_member(self) -> None:
        # The committed artifacts prove 14 members but say nothing about
        # claude-code; a fully proven *family* neighbour must not leak.
        self.install_real_evidence()
        reason = self.deny_with(
            self.requirements(["claude-code"]),
            support_scope={"codex-cli": {"status": "PASS"}},
        )
        self.assertIn("support scope member 'claude-code' not proven", reason)

    def test_auth_blocked_five_still_deny_the_full_adapter_scope(self) -> None:
        """The operator-mandated BLOCKED finding: even with every provable
        member proven (38 host-consumption + 14 terminal-proof), rule 8 denies
        the 57-member adapter scope on exactly the five OPEN_AUTH_BLOCKED
        members. Recorded and asserted — never excepted."""
        self.install_real_evidence()
        attested = {
            member: {"status": "PASS"} for member in lod.ADAPTER_SCOPE
            if member not in OPEN_AUTH_BLOCKED_FIVE
        }
        terminal = obl._terminal_proven_members(self.root, lod.ADAPTER_SCOPE)
        self.assertEqual(terminal, EXECUTION_FOURTEEN)
        self.assertEqual(
            set(attested) | terminal,
            set(lod.ADAPTER_SCOPE) - OPEN_AUTH_BLOCKED_FIVE,
            "every provable member must be provable by one of the two paths",
        )
        self.assertEqual(
            set(lod.ADAPTER_SCOPE) - set(attested) - terminal,
            OPEN_AUTH_BLOCKED_FIVE,
            "exactly the five auth-blocked members remain scope-unproven",
        )
        reason = self.deny_with(self.requirements(lod.ADAPTER_SCOPE), support_scope=attested)
        self.assertIn("support scope member 'amp' not proven", reason)


if __name__ == "__main__":
    unittest.main()
