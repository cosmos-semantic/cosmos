"""LC1.6 regression guards: the enforcement census (read-only composition layer).

Proves the required adversarial matrix for ``tools.cosmos_enforcement_census`` —
the census observes and classifies enforcement; it never strengthens, adds or
repairs it. Mapping of the 20 required proofs to tests:

 1. every rule appears exactly once ......... PopulationTests.
                                                test_every_authoritative_rule_appears_exactly_once
                                              + test_live_identity_and_digests_match_files
 2. drafts/superseded cannot silently enter . PopulationTests.
                                                test_draft_unattested_and_explanatory_cannot_enter
 3. duplicates cannot double-count .......... PopulationTests.
                                                test_duplicate_prompt_expression_never_double_counts
 4. deterministic ordering / reruns ......... PopulationTests.test_population_and_census_ordering_deterministic
                                              + DeterminismTests.test_identical_state_reproduces_same_census
 5. prompt text cannot classify BLOCK ....... ClassificationTests.test_prompt_prose_cannot_classify_block
 6. tests cannot classify runtime ........... ClassificationTests.test_unit_test_evidence_cannot_classify_block
 7. post-effect logging is not prevention ... ClassificationTests.test_post_effect_logging_cannot_prevent
 8. detector-only -> DETECT_ONLY ............ ClassificationTests.test_detector_nonzero_exit_stays_detect_only
 9. real reject -> BLOCK .................... ClassificationTests.test_real_reject_before_effect_classifies_block
10. optional CI != REMOTE_GATED ............. ClassificationTests.test_optional_remote_check_cannot_classify_remote_gated
11. mandatory remote -> REMOTE_GATED ........ ClassificationTests.test_mandatory_remote_protection_classifies_remote_gated
12. spec claims != OS_RUNTIME_ENFORCED ...... ClassificationTests.test_spec_text_cannot_classify_os_runtime
13. OS needs an unavoidable boundary ........ ClassificationTests.test_os_runtime_requires_unavoidable_boundary
14. dead/unwired code != enforcement ........ ClassificationTests.test_unwired_implementation_cannot_enforce
15. mocks/fixtures != production ............ ClassificationTests.test_mock_evidence_cannot_establish_production
16. partial coverage never promotes ......... ClassificationTests.test_partial_coverage_never_promotes_to_full
17. fail-open/bypass paths are surfaced ..... ClassificationTests.test_fail_open_paths_and_probe_errors_are_surfaced
18. strongest-class derivation deterministic  DerivationTests.test_strongest_class_precedence_and_tolerance
19. missing evidence stays visible .......... DerivationTests.test_missing_enforcement_evidence_stays_visible
20. identical state -> same material census . DeterminismTests.test_identical_state_reproduces_same_census

Plus live proofs: structural census invariants against the real tree, artifact
invariant verification (in-memory and against the committed artifact), and one
real-repo executed-probe test proving each rejection path actually refuses input.

Anti-false-positive design under test: a BLOCK layer forms only from an
*executed* pre-effect rejection whose ``execution_context`` is ``production``;
prompt prose, unit-test evidence, mocks, fixtures, post-effect logs, dead code
and spec claims are recorded as candidates and can never classify.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import stat
from tools import cosmos_proc as subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from tools import cosmos_enforcement_census as C

REPO = Path(__file__).resolve().parents[2]
ARTIFACT_PATH = REPO / C.ARTIFACT


def force_rmtree(path: Path) -> None:
    """Windows-safe tempdir removal: git object files are created read-only, so
    rmtree(ignore_errors=True) would silently leak whole fixture repos."""
    for root, _dirs, files in os.walk(path, topdown=False):
        for name in files:
            try:
                os.chmod(os.path.join(root, name), stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------

def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def write(root: Path, rel: str, content: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def make_repo(root: Path, files: dict[str, str]) -> Path:
    """A fixture repo: git init + files staged (population derives from tracked files)."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-lc16@example.invalid")
    git(root, "config", "user.name", "Cosmos LC1.6 Tests")
    git(root, "config", "commit.gpgsign", "false")
    for rel, content in files.items():
        write(root, rel, content)
    git(root, "add", "-A")
    return root


def ep_doc(*sections: tuple[int, str, str]) -> str:
    out = ["# Execution Protocol", ""]
    for num, title, body in sections:
        out += [f"## {num}. {title}", "", body, ""]
    return "\n".join(out)


def pr_doc(*units: tuple[str, str, str]) -> str:
    out = ["# Principles", "", "## Definitions", "",
           "Preamble prose: what an invariant, a governance requirement and a milestone are.", ""]
    for token, title, body in units:
        out += [f"### {token} \u2014 {title}", "", body, ""]
    return "\n".join(out)


def dec_doc(status: str, title: str) -> str:
    return f"# {title}\n\n**Status:** {status}\n\n## Decision\n\nNormative decision text.\n"


def agents_doc(*, read_order: bool = True, dup: bool = False, door: bool = False) -> str:
    parts = ["# Cosmos Agent Entry Point", ""]
    if read_order:
        parts += ["1. docs/EXECUTION-PROTOCOL.md", "2. docs/PRINCIPLES.md", ""]
    if dup:
        parts += ["**Decision autonomy rule (constitutional, docs/EXECUTION-PROTOCOL.md \u00a718):** "
                  "decide LOW/MEDIUM risk yourself and record it.", ""]
    parts += ["## Operating rule", "Identify the active work unit before implementing.", ""]
    if door:
        parts += ["<!-- COSMOS-AGENTS-DOOR:START -->", "# Doorway", "generated worldview block",
                  "<!-- COSMOS-AGENTS-DOOR:END -->", ""]
    return "\n".join(parts)


# Wiring files whose contents satisfy the MECHANISMS wiring patterns for that mechanism.
WIRING: dict[str, dict[str, str]] = {
    "commit-msg": {
        ".githooks/commit-msg": (
            "#!/bin/sh\n"
            "# fail-closed: missing interpreter exits 1\n"
            'python tools/cosmos_enforce.py commit-msg --root "$ROOT" --message-file "$1"\n'
        ),
    },
    "pre-push": {
        ".githooks/pre-push": (
            "#!/bin/sh\n"
            "# fail-closed\n"
            'python tools/cosmos_enforce.py push --root "$ROOT"\n'
        ),
    },
    "pre-commit": {
        ".githooks/pre-commit": (
            "#!/bin/sh\n"
            'python tools/cosmos_obligations.py --root "$ROOT" drift || exit 1\n'
            "# hygiene checks failed; commit blocked\n"
        ),
    },
    "post-commit": {
        ".githooks/post-commit": (
            "#!/bin/sh\n"
            'python tools/cosmos_capture_hook.py --root "$ROOT"\n'
        ),
    },
    "workflow": {
        ".github/workflows/cosmos-enforce.yml": (
            "name: cosmos-enforce\n"
            "on: [pull_request, push]\n"
            "jobs:\n"
            "  cosmos-certification:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: python tools/cosmos_enforce.py push --root .\n"
            "      - run: python tools/cosmos.py health --gate\n"
        ),
    },
    "health": {
        "tools/cosmos_capability_health.py": (
            "def health(root):\n"
            '    """claim_drift probe surface for the capability register."""\n'
            "    return 0\n"
        ),
    },
    "stop-hook": {
        ".claude/settings.json": (
            '{"hooks": {"Stop": [{"hooks": [{"command": ".claude/hooks/lifecycle.sh Stop"}]}]}}\n'
        ),
        ".claude/hooks/lifecycle.sh": (
            "#!/bin/sh\n"
            'exec python tools/cosmos_session_lifecycle.py "$@"\n'
        ),
        "tools/cosmos_session_lifecycle.py": (
            "from tools import cosmos_continuation\n"
            "\n"
            "def handle_hook(root, event, payload):\n"
            "    return cosmos_continuation.stop_hook_output(event, payload)\n"
        ),
        "tools/cosmos_continuation.py": (
            "def stop_hook_output(event, payload):\n"
            "    return '{\"decision\": \"block\", \"reason\": \"task declared\"}'\n"
        ),
    },
    "effect-gateway": {
        "runtime/cosmos_runtime/execution.py": (
            "# ExecutionEngine.run calls authorize_effect and raises AuthorizationBlocked "
            "before any adapter executes.\n"
        ),
        "runtime/cosmos_runtime/authorization.py": (
            "# Constitutional gates evaluated in the gateway: plan_before_code, "
            "scope_freeze, active_wave\n"
        ),
    },
    "certify": {
        "tools/cosmos_obligations.py": (
            "class ObligationError(Exception):\n"
            "    pass\n"
            "\n"
            "def certify(root, obligation_id, receipt_ref):\n"
            "    # gate verdict is recorded only after every gate passes\n"
            '    if not receipt_ref.startswith("chk-"):\n'
            '        raise ObligationError("receipt %s is missing or unreadable" % receipt_ref)\n'
            '    state = "CERTIFIED"  # hash chain verify\n'
            "    return state\n"
        ),
    },
    "scope-journal": {
        "tools/cosmos_enforce.py": (
            "def record_scope_denial(entry):\n"
            '    with open("governance/policy/scope-freeze-denials.jsonl", "a") as fh:\n'
            '        fh.write(entry + "\\n")\n'
        ),
        "governance/policy/scope-freeze-denials.jsonl": '{"ts": "fixture", "event": "denial"}\n',
    },
    "gates": {
        "runtime/cosmos_runtime/governance/gates.py": (
            "class ResponseGate:\n"
            '    """attested disposition contract"""\n'
            "\n"
            "\n"
            "class GatePipeline:\n"
            "    pass\n"
        ),
    },
}


def wire(root: Path, *names: str) -> dict[str, str]:
    files: dict[str, str] = {}
    for name in names:
        files.update(WIRING[name])
    for rel, content in files.items():
        write(root, rel, content)
    return files


# --------------------------------------------------------------------------------------
# Injected probe evidence (provenance is explicit: production vs test/mock)
# --------------------------------------------------------------------------------------

def reject_probe(probe_id: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "probe_id": probe_id, "status": "ok", "executed": True,
        "pre_effect_rejection": True, "execution_context": "production", "binding": None,
    }
    base.update(over)
    return base


def detect_probe(probe_id: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "probe_id": probe_id, "status": "ok", "executed": True,
        "pre_effect_rejection": None, "execution_context": "production", "binding": None,
    }
    base.update(over)
    return base


def os_probe(unavoidable: bool) -> dict[str, Any]:
    return {
        "probe_id": "os_boundary", "status": "ok", "executed": True,
        "pre_effect_rejection": None, "execution_context": "production", "binding": None,
        "boundary_files_present": ["Dockerfile"] if unavoidable else [],
        "unavoidable": unavoidable,
    }


def standard_probes() -> dict[str, dict[str, Any]]:
    return {
        "commit_msg": reject_probe("commit_msg", happy_path_accepted=True),
        "pre_push": reject_probe("pre_push"),
        "pre_commit_drift": reject_probe("pre_commit_drift"),
        "stop_hook": reject_probe("stop_hook", task_declared=True,
                                  hook_stdout={"decision": "block"}),
        "certify_gate": reject_probe(
            "certify_gate",
            attempt={"raised": True, "error": "ObligationError: receipt chk-000 is missing or unreadable"},
            ledger_unchanged=True, durable_copy_created=False, rejection_point="receipt_gate",
        ),
        "effect_deny": reject_probe(
            "effect_deny", constitutional_gate=True,
            control_read={"result": "read-allowed"},
            attempt_write={"blocked": True, "reason": "plan_before_code"},
        ),
        "blocker_gate": reject_probe("blocker_gate", intercepted=True),
        "health_gate": detect_probe("health_gate", gate_pass=True, exit=0),
        "obligations": detect_probe("obligations",
                                    verify={"exit": 0}, reconcile={"exit": 0}, drift={"exit": 0}),
        "os_boundary": os_probe(False),
    }


REMOTE_NO_CHECK: dict[str, Any] = {
    "status": "observed", "observed_at": "2026-09-25T00:00:00+00:00", "source": ["fixture"],
    "branch_protection": {"active": False},
    "required_status_checks": {"present": False,
                               "how": "fixture: branch protection inactive", "evidence": []},
    "rulesets": [], "workflow_execution": {},
}

REMOTE_REQUIRED: dict[str, Any] = {
    "status": "observed", "observed_at": "2026-09-25T00:00:00+00:00", "source": ["fixture"],
    "branch_protection": {"active": True},
    "required_status_checks": {"present": True,
                               "how": "fixture: required check bound",
                               "evidence": [{"path": "branch_protection"}]},
    "rulesets": [{"id": 1, "name": "Protect default branch", "enforcement": "active",
                  "rules": ["deletion", "non_fast_forward"], "bypass_actors": 0}],
    "workflow_execution": {},
}

REMOTE_RULESET_ONLY: dict[str, Any] = {
    "status": "observed", "observed_at": "2026-09-25T00:00:00+00:00", "source": ["fixture"],
    "branch_protection": {"active": False},
    "required_status_checks": {"present": False,
                               "how": "fixture: no required check", "evidence": []},
    "rulesets": [{"id": 1, "name": "Protect default branch", "enforcement": "active",
                  "rules": ["deletion", "non_fast_forward"], "bypass_actors": 0}],
    "workflow_execution": {},
}


def fx_census(root: Path, probes: dict[str, dict[str, Any]] | None = None,
              remote: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fixture census: injected/absent probes, never a live gh or probe run."""
    return C.collect(root, probe_results=probes, remote=remote,
                     run_probes=False, run_remote=False)


def record(census: dict[str, Any], rule_id: str) -> dict[str, Any]:
    return next(r for r in census["rules"] if r["rule_id"] == rule_id)


def checked(rec: dict[str, Any], mechanism_id: str) -> dict[str, Any]:
    return next(c for c in rec["mechanisms_checked"] if c["mechanism_id"] == mechanism_id)


class FixtureCase(unittest.TestCase):
    """Base: tempdir fixtures with cleanup that tolerates Windows handle latency."""

    def tmpdir(self) -> Path:
        path = Path(tempfile.mkdtemp(prefix="lc16test-"))
        self.addCleanup(force_rmtree, path)
        return path


# --------------------------------------------------------------------------------------
# 1-4: population proofs (live + fixture)
# --------------------------------------------------------------------------------------

class PopulationTests(FixtureCase):

    def test_every_authoritative_rule_appears_exactly_once(self) -> None:
        pop = C.derive_population(REPO)
        ids = [r["rule_id"] for r in pop["included"]]
        self.assertEqual(len(ids), len(set(ids)), "duplicate rule identities")
        self.assertEqual(sum(pop["by_source"].values()), len(ids))
        # census records cover exactly the population, once each
        census = fx_census(REPO)
        census_ids = [r["rule_id"] for r in census["rules"]]
        self.assertEqual(census_ids, ids, "census.rules must mirror population order/content")
        # every rule is mapped to mechanisms; no stale map keys, no unknown mechanisms
        self.assertEqual(set(ids), set(C.RULE_MECHANISMS))
        mapped = {m for ms in C.RULE_MECHANISMS.values() for m in ms}
        self.assertTrue(mapped <= set(C.MECHANISMS), f"unknown mechanisms: {mapped - set(C.MECHANISMS)}")
        # no silent drops: excluded candidates use only the closed reason vocabulary,
        # every bucket is reported (zeroes included), and identities are unique
        reasons = set(pop["excluded_by_reason"])
        self.assertEqual(reasons, set(C.EXCLUSION_REASONS), "all exclusion buckets must be reported")
        self.assertEqual(sum(pop["excluded_by_reason"].values()), len(pop["excluded"]))
        cand_ids = [e["candidate_id"] for e in pop["excluded"]]
        self.assertEqual(len(cand_ids), len(set(cand_ids)))
        # ambiguous authority is a recorded subset of excluded candidates
        amb = set(pop["ambiguous_authority"])
        amb_ex = {e["candidate_id"] for e in pop["excluded"] if e["reason"] == C.R_AMBIGUOUS}
        self.assertTrue(amb <= amb_ex)

    def test_live_identity_and_digests_match_files(self) -> None:
        pop = C.derive_population(REPO)
        for rule in pop["included"]:
            with self.subTest(rule=rule["rule_id"]):
                src = (REPO / rule["source_path"]).read_text(encoding="utf-8", errors="replace")
                self.assertEqual(C._sha256(src), rule["source_digest"],
                                 "source digest must match the live file")
                unit_text = C._unit_text_for(REPO, rule)
                self.assertEqual(C._unit_digest(unit_text), rule["unit_digest"],
                                 "unit digest must match the live unit text")
                for key in ("locator", "authority", "title", "normalized_invariant"):
                    self.assertTrue(rule[key], f"{rule['rule_id']}: identity field {key} empty")

    def test_draft_unattested_and_explanatory_cannot_enter(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": (
                "# Execution Protocol\n\n"
                "## Purpose\n\nWhy the protocol exists (explanatory).\n\n"
                "## 4. Change tied to parent task\n\nEvery change declares its parent task.\n"
            ),
            "governance/decisions/DEC-2026-0922-01-LAUNCH-FREEZE.md":
                dec_doc("ATTESTED \u2014 committed by the operator.", "Launch convergence freeze"),
            "governance/decisions/DEC-2026-0920-01.md":
                dec_doc("DRAFT \u2014 awaiting operator attestation.", "Draft decision"),
            "governance/decisions/DEC-2026-0920-02.md":
                "# Mystery decision\n\n## Decision\n\nNo Status line anywhere.\n",
        })
        pop = C.derive_population(root)
        ids = {r["rule_id"] for r in pop["included"]}
        self.assertEqual(ids, {"EP-4", "DEC-2026-0922-01"})
        excluded = {e["candidate_id"]: e["reason"] for e in pop["excluded"]}
        self.assertEqual(excluded.get("DEC-2026-0920-01"), C.R_NON_ATTESTED)
        self.assertEqual(excluded.get("DEC-2026-0920-02"), C.R_AMBIGUOUS)
        self.assertEqual(excluded.get("EP-PURPOSE"), C.R_EXPLANATORY)
        # nothing excluded may appear in the authoritative population
        self.assertTrue(ids.isdisjoint(excluded))
        self.assertEqual(pop["ambiguous_authority"], ["DEC-2026-0920-02"])
        # note: the suffixed attested filename yields the canonical short id
        self.assertIn("DEC-2026-0922-01", ids)

    def test_duplicate_prompt_expression_never_double_counts(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (18, "Decision autonomy", "LOW/MEDIUM risk decisions are decided and recorded without asking."),
            ),
            "AGENTS.md": agents_doc(read_order=False, dup=True, door=True),
        })
        pop = C.derive_population(root)
        ids = [r["rule_id"] for r in pop["included"]]
        self.assertEqual(ids, ["EP-18"], "the prompt restatement must not add or replace a rule")
        dups = pop["duplicate_expressions"]
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0]["mapped_rule"], "EP-18")
        self.assertTrue(dups[0]["candidate_id"].startswith("AGENTS-"))
        dup_rec = next(e for e in pop["excluded"] if e["reason"] == C.R_DUPLICATE)
        self.assertEqual(dup_rec["mapped_rule"], "EP-18")
        self.assertEqual(pop["excluded_by_reason"][C.R_DUPLICATE], 1)
        # other prompt units are accounted for, not silently dropped
        self.assertEqual(pop["excluded_by_reason"][C.R_PROMPT_SURFACE], 1)
        self.assertEqual(pop["excluded_by_reason"][C.R_DYNAMIC], 1)

    def test_population_and_census_ordering_deterministic(self) -> None:
        root = self.tmpdir()
        files = {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (4, "Change tied to parent task", "Every change declares its parent task."),
                (13, "Informed escalation", "Escalate with durable evidence."),
            ),
            "docs/PRINCIPLES.md": pr_doc(
                ("I-07", "Durable truth", "Transitions are traceable in git."),
            ),
            "governance/decisions/DEC-2026-0920-01.md":
                dec_doc("DRAFT \u2014 awaiting attestation.", "Draft"),
            "AGENTS.md": agents_doc(read_order=True, dup=False, door=True),
            "CLAUDE.md": "See AGENTS.md\n",
        }
        make_repo(root, files)
        first = C.derive_population(root)
        second = C.derive_population(root)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        c1 = fx_census(root)
        c2 = fx_census(root)
        self.assertEqual(json.dumps(c1, sort_keys=True), json.dumps(c2, sort_keys=True))
        pop_ids = [r["rule_id"] for r in first["included"]]
        self.assertEqual([r["rule_id"] for r in c1["rules"]], pop_ids)
        # excluded candidates come back in a stable order too
        self.assertEqual([e["candidate_id"] for e in first["excluded"]],
                         [e["candidate_id"] for e in second["excluded"]])


# --------------------------------------------------------------------------------------
# 5-17: classification semantics (fixtures with explicit evidence provenance)
# --------------------------------------------------------------------------------------

class ClassificationTests(FixtureCase):

    def _ep4_repo(self) -> Path:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (4, "Change tied to parent task",
                 "Every change declares its parent task; commits carry Plan/Work-Unit trailers."),
            ),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "commit-msg", "pre-push", "effect-gateway")
        return root

    def test_prompt_prose_cannot_classify_block(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (13, "Informed escalation",
                 "The blocker gate blocks incomplete reports; guards block unsafe actions; "
                 "enforcement rejects every violation at the commit gate."),
            ),
            "AGENTS.md": agents_doc(),
        })
        census = fx_census(root)
        rec = record(census, "EP-13")
        self.assertEqual(rec["strongest_class"], C.PROMPT_ONLY)
        self.assertEqual(rec["blocking_layers"], [])
        self.assertEqual(rec["actual_enforcement"]["layers"], ["prompt-corpus"])
        # the prose *claims* enforcement — recorded, never classifying
        self.assertTrue(rec["claimed_enforcement"]["components"],
                        "claim extraction must record the prose's enforcement claims")
        self.assertEqual(census["aggregates"]["class_counts"][C.BLOCK], 0)

    def test_unit_test_evidence_cannot_classify_block(self) -> None:
        root = self._ep4_repo()
        probes = {"commit_msg": reject_probe("commit_msg", execution_context="unit_test")}
        census = fx_census(root, probes=probes)
        rec = record(census, "EP-4")
        self.assertEqual(rec["strongest_class"], C.PROMPT_ONLY)
        self.assertEqual(rec["blocking_layers"], [])
        cand = checked(rec, "commit-msg-hook")
        self.assertEqual(cand["status"], "FOUND", "wiring exists — and that alone proves nothing")
        self.assertEqual(cand["candidate_class"], C.BLOCK)
        self.assertIn("not proven", cand["reason"])

    def test_mock_evidence_cannot_establish_production(self) -> None:
        root = self._ep4_repo()
        for context in ("mock", "fixture", "staging", ""):
            with self.subTest(execution_context=context):
                probes = {"commit_msg": reject_probe("commit_msg", execution_context=context)}
                census = fx_census(root, probes=probes)
                rec = record(census, "EP-4")
                self.assertEqual(rec["strongest_class"], C.PROMPT_ONLY)
                self.assertEqual(rec["blocking_layers"], [])

    def test_real_reject_before_effect_classifies_block(self) -> None:
        root = self._ep4_repo()
        probes = {"commit_msg": reject_probe("commit_msg", happy_path_accepted=True)}
        census = fx_census(root, probes=probes)
        rec = record(census, "EP-4")
        self.assertEqual(rec["strongest_class"], C.BLOCK)
        self.assertEqual(rec["blocking_layers"], ["commit-msg-hook"])
        layer = next(l for l in rec["enforcement_layers"] if l["mechanism_id"] == "commit-msg-hook")
        self.assertEqual(layer["evidence"]["execution"], "executed_reject_before_effect")
        self.assertEqual(layer["evidence"]["execution_context"], "production")
        self.assertIs(layer["evidence"]["happy_path_control"], True)
        # mechanisms without executed evidence stay visible as candidates
        self.assertEqual(checked(rec, "pre-push-hook")["candidate_class"], C.BLOCK)
        self.assertIn("not proven", checked(rec, "pre-push-hook")["reason"])

    def test_post_effect_logging_cannot_prevent(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "governance/decisions/DEC-2026-0922-01-LAUNCH-CONVERGENCE-FREEZE.md":
                dec_doc("ATTESTED \u2014 committed by the operator.", "Launch freeze"),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "scope-journal")
        census = fx_census(root)
        rec = record(census, "DEC-2026-0922-01")
        self.assertEqual(rec["strongest_class"], C.DETECT_ONLY)
        self.assertEqual(rec["blocking_layers"], [])
        layer = rec["enforcement_layers"][0]
        self.assertEqual(layer["mechanism_id"], "scope-denial-journal")
        self.assertIn("post-hoc", layer["effect_on_violation"])
        self.assertIn("scope-denial-journal", rec["detection_backstop"][0]["mechanism_id"])
        # the block-kind mechanisms that were never executed remain candidates
        self.assertEqual(checked(rec, "commit-msg-hook")["candidate_class"], C.BLOCK)

    def test_detector_nonzero_exit_stays_detect_only(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (16, "Claimed capability health", "Claimed capabilities must be live-working."),
            ),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "workflow", "health")
        # a detector that exits non-zero on violation — still not prevention
        probes = {"health_gate": detect_probe("health_gate", gate_pass=False, exit=1,
                                              pre_effect_rejection=True)}
        census = fx_census(root, probes=probes)
        rec = record(census, "EP-16")
        self.assertEqual(rec["strongest_class"], C.DETECT_ONLY)
        self.assertEqual(rec["blocking_layers"], [])
        self.assertIn("health-gate", rec["actual_enforcement"]["layers"])

    def test_optional_remote_check_cannot_classify_remote_gated(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (6, "Merge governance", "Merges are governed by the landing board and required checks."),
            ),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "workflow")
        # scenario A: remote observed but nothing is required (CI merely runs)
        census = fx_census(root, remote=copy.deepcopy(REMOTE_NO_CHECK))
        rec = record(census, "EP-6")
        self.assertEqual(rec["strongest_class"], C.DETECT_ONLY)
        self.assertEqual(rec["remote_layers"], [])
        self.assertEqual(checked(rec, "branch-protection-required-check")["status"], "ABSENT")
        # scenario B: remote observation unavailable — binding unproven either way
        census = fx_census(root, remote=None)
        rec = record(census, "EP-6")
        self.assertNotEqual(rec["strongest_class"], C.REMOTE_GATED)
        self.assertEqual(checked(rec, "branch-protection-required-check")["status"], "UNAVAILABLE")

    def test_mandatory_remote_protection_classifies_remote_gated(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (6, "Merge governance", "Merges are governed by the landing board and required checks."),
            ),
            "docs/PRINCIPLES.md": pr_doc(
                ("I-07", "Durable truth", "Every material transition is traceable in git."),
            ),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "workflow")
        # required status check bound at the remote
        census = fx_census(root, remote=copy.deepcopy(REMOTE_REQUIRED))
        rec = record(census, "EP-6")
        self.assertEqual(rec["strongest_class"], C.REMOTE_GATED)
        self.assertEqual(rec["remote_layers"], ["branch-protection-required-check"])
        layer = next(l for l in rec["enforcement_layers"]
                     if l["mechanism_id"] == "branch-protection-required-check")
        self.assertEqual(layer["evidence"]["binding"], "PROVEN")
        # active ruleset with no bypass actors binds the default branch
        census = fx_census(root, remote=copy.deepcopy(REMOTE_RULESET_ONLY))
        rec = record(census, "PR-I-07")
        self.assertEqual(rec["strongest_class"], C.REMOTE_GATED)
        self.assertEqual(rec["remote_layers"], ["remote-ruleset"])

    def test_spec_text_cannot_classify_os_runtime(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/PRINCIPLES.md": pr_doc(
                ("I-08", "Defensible boundaries",
                 "The OS runtime sandbox (seccomp/LSM/container) enforces every effect."),
            ),
            "AGENTS.md": agents_doc(),
        })
        census = fx_census(root, probes={"os_boundary": os_probe(False)})
        rec = record(census, "PR-I-08")
        self.assertEqual(rec["strongest_class"], C.PROMPT_ONLY)
        self.assertNotIn(C.OS_RUNTIME_ENFORCED, [l["class"] for l in rec["enforcement_layers"]])
        self.assertEqual(census["aggregates"]["class_counts"][C.OS_RUNTIME_ENFORCED], 0)

    def test_os_runtime_requires_unavoidable_boundary(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/PRINCIPLES.md": pr_doc(
                ("I-08", "Defensible boundaries", "Effects cross unavoidable OS-enforced boundaries."),
            ),
            "AGENTS.md": agents_doc(),
        })
        write(root, "Dockerfile", "FROM scratch\n")   # boundary *files* present...
        # ...but the probe says no unavoidable boundary wraps effect execution
        census = fx_census(root, probes={"os_boundary": os_probe(False)})
        rec = record(census, "PR-I-08")
        self.assertEqual(rec["strongest_class"], C.PROMPT_ONLY,
                         "boundary files without an unavoidable boundary prove nothing")
        # positive control: unavoidable boundary proven -> OS class, winning precedence
        census = fx_census(root, probes={"os_boundary": os_probe(True)})
        rec = record(census, "PR-I-08")
        self.assertEqual(rec["strongest_class"], C.OS_RUNTIME_ENFORCED)
        layer = next(l for l in rec["enforcement_layers"] if l["kind"] == "os_runtime")
        self.assertEqual(layer["evidence"]["execution"], "unavoidable_boundary")

    def test_unwired_implementation_cannot_enforce(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "governance/decisions/DEC-2026-0922-02-RESPONSE-GATE.md":
                dec_doc("ATTESTED \u2014 committed by the operator.", "Response gate"),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "gates")
        census = fx_census(root)
        rec = record(census, "DEC-2026-0922-02")
        self.assertEqual(rec["strongest_class"], C.NONE)
        self.assertTrue(rec["no_technical_enforcement_found"])
        self.assertEqual(rec["actual_enforcement"]["entry_point"], "no qualifying enforcement point found")
        cand = checked(rec, "response-gate")
        self.assertEqual(cand["status"], "UNWIRED")
        self.assertEqual(cand["candidate_class"], C.BLOCK)
        self.assertIn("no production callers", cand["reason"])
        # the unwired claim-vs-reality finding is surfaced on the rule
        self.assertTrue(any("unwired" in f for f in rec.get("claim_findings", [])))

    def test_partial_coverage_never_promotes_to_full(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (18, "Decision autonomy", "LOW/MEDIUM risk decisions are decided and recorded."),
            ),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "stop-hook")
        census = fx_census(root, probes={"stop_hook": reject_probe("stop_hook")})
        rec = record(census, "EP-18")
        self.assertEqual(rec["strongest_class"], C.BLOCK)
        self.assertEqual(rec["strongest_coverage"], "PARTIAL",
                         "BLOCK on the Claude Code path must not become unconditional BLOCK")
        self.assertIn("not wired on opencode, codex", " | ".join(rec["coverage_limitations"]))
        self.assertNotEqual(rec["strongest_coverage"], "FULL")
        self.assertTrue(rec["bypass_findings"], "bypass paths must be recorded")
        agg = census["aggregates"]
        self.assertIn("EP-18", agg["partial_coverage_rule_ids"])
        self.assertEqual(agg["full_coverage_rules"],
                         sum(1 for r in census["rules"] if r["strongest_coverage"] == "FULL"))

    def test_fail_open_paths_and_probe_errors_are_surfaced(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (7, "Durable records", "Ledger drift and hygiene failures block commits."),
            ),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "pre-commit")
        probes = {
            "pre_commit_drift": reject_probe("pre_commit_drift"),
            "health_gate": {"probe_id": "health_gate", "status": "error", "executed": False,
                            "pre_effect_rejection": None, "binding": None, "error": "boom"},
        }
        census = fx_census(root, probes=probes)
        rec = record(census, "EP-7")
        self.assertEqual(rec["strongest_class"], C.BLOCK)
        layer = next(l for l in rec["enforcement_layers"] if l["mechanism_id"] == "pre-commit-drift-hygiene")
        self.assertIn("FAIL-OPEN", layer["evidence"]["fail_mode"],
                      "the pre-commit fail-open path must be recorded on the layer itself")
        joined = " | ".join(rec["bypass_findings"])
        self.assertIn("missing python/tools degrades to allow", joined)
        self.assertTrue(any("fails OPEN" in f for f in rec.get("claim_findings", [])))
        # a probe that errored is reported, never hidden
        self.assertEqual(census["aggregates"]["probe_errors"], ["health_gate"])


# --------------------------------------------------------------------------------------
# 18-19: derivation and negative-evidence proofs
# --------------------------------------------------------------------------------------

class DerivationTests(FixtureCase):

    def test_strongest_class_precedence_and_tolerance(self) -> None:
        self.assertEqual(
            C.CLASS_PRECEDENCE,
            (C.OS_RUNTIME_ENFORCED, C.REMOTE_GATED, C.BLOCK, C.DETECT_ONLY, C.PROMPT_ONLY, C.NONE),
        )
        all_classes = [C.PROMPT_ONLY, C.DETECT_ONLY, C.BLOCK, C.REMOTE_GATED, C.OS_RUNTIME_ENFORCED]
        orders = [
            list(all_classes),
            list(reversed(all_classes)),
            [all_classes[i] for i in (3, 0, 4, 1, 2)],
            [all_classes[(i * 3) % 5] for i in range(7)],          # odd iterator
            [c for c in (x for x in all_classes)],                  # nested generator
        ]
        for order in orders:
            layers = ({"class": c} for c in order)                  # exhausted-safe generator
            self.assertEqual(C.classify_strongest(layers), C.OS_RUNTIME_ENFORCED)
        # pairwise chain: the stronger always wins, in either order
        chain = [(C.PROMPT_ONLY, C.DETECT_ONLY), (C.DETECT_ONLY, C.BLOCK),
                 (C.BLOCK, C.REMOTE_GATED), (C.REMOTE_GATED, C.OS_RUNTIME_ENFORCED)]
        for weaker, stronger in chain:
            self.assertEqual(C.classify_strongest([{"class": weaker}, {"class": stronger}]), stronger)
            self.assertEqual(C.classify_strongest([{"class": stronger}, {"class": weaker}]), stronger)
        # malformed / junk evidence never invents a class
        junk = [42, None, "junk", {"kind": "nonsense"}, {"class": "BOGUS"}, {}, {"kind": "prompt"}]
        self.assertEqual(C.classify_strongest(junk), C.PROMPT_ONLY)
        self.assertEqual(C.classify_strongest([42, "x"]), C.NONE)
        self.assertEqual(C.classify_strongest(42), C.NONE)
        self.assertEqual(C.classify_strongest(None), C.NONE)
        self.assertEqual(C.classify_strongest([]), C.NONE)
        self.assertEqual(C.classify_strongest({}), C.NONE)
        # kind-only records are tolerated, dict-of-layers input works
        self.assertEqual(C.classify_strongest([{"class": None, "kind": "remote"}]), C.REMOTE_GATED)
        self.assertEqual(C.classify_strongest({"a": {"kind": "block"}}), C.BLOCK)

    def test_missing_enforcement_evidence_stays_visible(self) -> None:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (2, "Scope before implementation",
                 "Enforcement lives at tools/missing_component.py and never blocks anything."),
            ),
            "AGENTS.md": agents_doc(read_order=False, dup=False, door=False),
        })
        census = fx_census(root)
        rec = record(census, "EP-2")
        self.assertEqual(rec["strongest_class"], C.NONE)
        self.assertTrue(rec["no_technical_enforcement_found"])
        self.assertEqual(rec["actual_enforcement"]["entry_point"], "no qualifying enforcement point found")
        # the prompt surface has no reference to this rule — recorded as such
        self.assertEqual(checked(rec, "prompt-corpus")["status"], "NOT_FOUND")
        # the claimed component does not exist — recorded as missing evidence
        self.assertIn("tools/missing_component.py", rec["claimed_enforcement"]["missing"])
        agg = census["aggregates"]
        self.assertIn("EP-2", agg["missing_evidence_rule_ids"])
        self.assertIn("prompt-corpus", agg["missing_mechanism_ids"])
        self.assertIn("EP-2", agg["no_technical_enforcement_rule_ids"])
        self.assertEqual(agg["class_counts"][C.NONE], 1)


# --------------------------------------------------------------------------------------
# 20: material determinism
# --------------------------------------------------------------------------------------

class DeterminismTests(FixtureCase):

    def _standard_repo(self) -> Path:
        root = self.tmpdir()
        make_repo(root, standard_files())
        wire(root, "commit-msg", "pre-push", "pre-commit", "post-commit", "workflow",
             "health", "stop-hook", "effect-gateway", "certify", "scope-journal", "gates")
        return root

    def test_identical_state_reproduces_same_census(self) -> None:
        root = self._standard_repo()
        probes = standard_probes()
        remote = copy.deepcopy(REMOTE_REQUIRED)
        first = fx_census(root, probes=probes, remote=remote)
        second = fx_census(root, probes=probes, remote=remote)
        blob1 = json.dumps(first, sort_keys=True, ensure_ascii=False)
        blob2 = json.dumps(second, sort_keys=True, ensure_ascii=False)
        self.assertEqual(blob1, blob2,
                         "identical repository state must reproduce the same material census")
        # and the aggregate counts are internally consistent
        agg = first["aggregates"]
        self.assertEqual(sum(agg["class_counts"].values()), agg["total_rules"])
        self.assertEqual(agg["total_rules"], len(first["rules"]))


def standard_files() -> dict[str, str]:
    """A fixture exercising every source class: EP/PR/DEC(attested+draft+unresolved),
    policy exclusions, prompt duplicates/door, and real wiring files."""
    return {
        "docs/EXECUTION-PROTOCOL.md": ep_doc(
            (4, "Change tied to parent task",
             "Every implementation change declares its parent task; commits carry "
             "Plan/Work-Unit trailers."),
            (6, "Merge governance",
             "Merges to the default branch are governed by the landing board and required checks."),
            (7, "Durable records",
             "Ledger drift and hygiene failures block commits; captures run post-commit."),
            (13, "Informed escalation",
             "Escalate through the blocker gate with durable evidence before stopping."),
            (18, "Decision autonomy",
             "LOW/MEDIUM risk decisions are decided and recorded without asking."),
        ),
        "docs/PRINCIPLES.md": pr_doc(
            ("I-07", "Durable truth", "Every material transition is traceable in git."),
            ("I-08", "Defensible boundaries", "Effects cross defensible boundaries."),
        ),
        "governance/decisions/DEC-2026-0922-01-LAUNCH-CONVERGENCE-FREEZE.md":
            dec_doc("ATTESTED \u2014 committed by the operator.", "Launch convergence freeze"),
        "governance/decisions/DEC-2026-0922-02-RESPONSE-GATE.md":
            dec_doc("ATTESTED \u2014 committed by the operator.", "Response gate"),
        "governance/decisions/DEC-2026-0920-01.md":
            dec_doc("DRAFT \u2014 awaiting operator attestation.", "Draft decision"),
        "governance/decisions/DEC-2026-0920-02.md":
            "# Mystery decision\n\n## Decision\n\nNo Status line anywhere.\n",
        "governance/policy/guard-policy.json":
            '{"protected_globs": ["docs/**", "governance/**"]}\n',
        "governance/checks/required-checks.json":
            '{"schema": "cosmos.required-checks/1"}\n',
        "governance/policy/scope-freeze-denials.jsonl":
            '{"ts": "fixture", "event": "denial"}\n',
        "AGENTS.md": agents_doc(read_order=True, dup=True, door=True),
        "CLAUDE.md": "See AGENTS.md\n",
    }


# --------------------------------------------------------------------------------------
# Live proofs: structural invariants, artifact invariants, executed probes
# --------------------------------------------------------------------------------------

class LiveCensusTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.census = C.collect(REPO, run_probes=False, run_remote=False)

    def test_live_census_satisfies_all_artifact_invariants(self) -> None:
        payload = {
            "schema": C.SCHEMA,
            "verification": {"focused_tests": "in-memory live census (nothing written)"},
            "census": self.census,
        }
        errors = C.verify_artifact(REPO, payload)
        self.assertEqual(errors, [], "live census must satisfy every artifact invariant")
        agg = self.census["aggregates"]
        self.assertEqual(sum(agg["class_counts"].values()), agg["total_rules"])
        self.assertEqual(agg["total_rules"], len(self.census["rules"]))
        # census order mirrors population order
        self.assertEqual([r["rule_id"] for r in self.census["rules"]],
                         self.census["population"]["rule_ids"])


class CommittedArtifactTests(unittest.TestCase):

    @unittest.skipUnless(ARTIFACT_PATH.exists(),
                         "artifact is generated after the first focused run; the committed "
                         "artifact is validated by the ratchet, CI and --verify-artifact")
    def test_committed_artifact_verifies_against_live_tree(self) -> None:
        payload = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
        errors = C.verify_artifact(REPO, payload)
        self.assertEqual(errors, [], "committed artifact must match the live tree")
        self.assertEqual(payload["schema"], C.SCHEMA)
        self.assertEqual(payload["work_unit"], "LC1.6")
        self.assertEqual(payload["source"]["base"], "4c6c809505d3becc50941b4f7cb543bb15c224e5")
        self.assertTrue(payload["verification"]["focused_tests"])
        summary = payload["summary"]
        live_count = len(C.derive_population(REPO)["included"])
        self.assertEqual(summary["authoritative_rules"], live_count)
        self.assertEqual(sum(summary["class_counts"].values()), live_count)
        for cls in C.CLASS_PRECEDENCE:   # zeroes must be explicit buckets
            self.assertIn(cls, summary["class_counts"])


def _worktree_listing_lines() -> list[str]:
    """Current `git worktree list` lines of the SHARED admin, stripped."""
    listing = subprocess.run(["git", "-C", str(REPO), "worktree", "list"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", check=True).stdout
    return [ln.strip() for ln in listing.splitlines() if ln.strip()]


class LiveProbeTests(unittest.TestCase):
    """The one real-repo executed-probe test: every claimed reject path actually refuses."""

    @classmethod
    def setUpClass(cls) -> None:
        # Baseline the shared git admin BEFORE this run's probes register
        # their throwaway lc16-wt-* worktree. The admin is shared with
        # concurrent census runs from other checkouts (foreign agents run
        # these on this machine), so entries that already exist here are
        # never this run's leak.
        cls._pre_probe_worktrees = {
            ln for ln in _worktree_listing_lines() if "lc16-wt-" in ln}
        cls.probes = C.run_probes(REPO)

    def test_commit_msg_rejects_bad_and_accepts_good(self) -> None:
        p = self.probes["commit_msg"]
        self.assertEqual(p["status"], "ok", f"probe error: {p.get('error')}")
        self.assertEqual(p["execution_context"], "production")
        self.assertNotEqual(p["enforcer_direct"]["bad_exit"], 0, "bad message must be refused")
        self.assertEqual(p["enforcer_direct"]["good_exit"], 0, "conforming message must pass")
        self.assertTrue(p["pre_effect_rejection"])
        self.assertTrue(p["happy_path_accepted"])
        if p["git_stack"]["commit_refused"]:
            self.assertEqual(p["git_stack"]["refused_by"], "commit-msg")

    def test_pre_push_refuses_violating_range(self) -> None:
        p = self.probes["pre_push"]
        self.assertEqual(p["status"], "ok", f"probe error: {p.get('error')}")
        self.assertEqual(p["fixture_commit"]["commit_exit"], 0, "bypassed fixture commit must stage")
        self.assertNotEqual(p["enforcer_push"]["exit"], 0, "enforcer push must refuse the range")
        self.assertTrue(p["pre_effect_rejection"])

    def test_pre_commit_drift_refuses_then_cleans(self) -> None:
        p = self.probes["pre_commit_drift"]
        self.assertEqual(p["status"], "ok")
        self.assertNotEqual(p["drift_after_plan_edit"]["exit"], 0, "plan edit must trigger drift")
        self.assertEqual(p["drift_clean_control"]["exit"], 0, "reverted tree must drift clean")
        self.assertTrue(p["pre_effect_rejection"])

    def test_stop_hook_returns_block(self) -> None:
        p = self.probes["stop_hook"]
        self.assertEqual(p["status"], "ok")
        self.assertEqual(p["hook_stdout"].get("decision"), "block")
        self.assertTrue(p["pre_effect_rejection"])

    def test_certify_gate_rejects_before_any_write(self) -> None:
        p = self.probes["certify_gate"]
        self.assertEqual(p["status"], "ok")
        self.assertTrue(p["attempt"]["raised"], "certify must refuse the invalid receipt")
        self.assertTrue(p["attempt"]["error"])
        self.assertTrue(p["ledger_unchanged"], "no ledger event may be written")
        self.assertFalse(p["durable_copy_created"], "no durable receipt copy may be written")
        self.assertTrue(p["pre_effect_rejection"])
        self.assertNotEqual(p["rejection_point"], "none")
        if "missing or unreadable" in p["attempt"]["error"]:
            self.assertEqual(p["rejection_point"], "receipt_gate")

    def test_effect_gateway_denies_before_execution(self) -> None:
        p = self.probes["effect_deny"]
        self.assertEqual(p["status"], "ok")
        self.assertIn("result", p["control_read"])
        self.assertTrue(p["attempt_write"]["blocked"], "unplanned write must be blocked")
        self.assertTrue(p["constitutional_gate"], "denial must cite a constitutional gate")
        self.assertTrue(p["pre_effect_rejection"])

    def test_blocker_gate_intercepts_without_evidence(self) -> None:
        p = self.probes["blocker_gate"]
        self.assertEqual(p["status"], "ok")
        self.assertTrue(p["intercepted"])
        self.assertTrue(p["pre_effect_rejection"])

    def test_health_gate_runs_and_passes(self) -> None:
        p = self.probes["health_gate"]
        self.assertEqual(p["status"], "ok")
        self.assertIs(p["gate_pass"], True, "capability claim drift detected by the gate")
        self.assertIsNone(p["pre_effect_rejection"], "a detector makes no prevention claim")

    def test_obligation_ledger_verifies_clean(self) -> None:
        p = self.probes["obligations"]
        self.assertEqual(p["status"], "ok")
        self.assertEqual(p["verify"]["exit"], 0)
        self.assertTrue(any("chain_valid" in ln for ln in p["verify"]["tail"]))
        self.assertEqual(p["reconcile"]["exit"], 0)
        self.assertTrue(any("clean" in ln for ln in p["reconcile"]["tail"]))
        self.assertEqual(p["drift"]["exit"], 0)

    def test_os_boundary_reports_no_unavoidable_boundary(self) -> None:
        p = self.probes["os_boundary"]
        self.assertEqual(p["status"], "ok")
        self.assertIs(p["unavoidable"], False)
        self.assertEqual(p["boundary_files_present"], [])

    def test_no_probe_errored_and_worktree_was_released(self) -> None:
        details = {k: v.get("error") for k, v in self.probes.items() if v.get("status") == "error"}
        self.assertEqual(details, {}, f"probe errors must surface: {details}")
        # LC1.24 robustness (DEC-2026-0927-01): the census probes register
        # their throwaway worktree in the SHARED git admin, so an instant
        # whole-listing `assertNotIn("lc16-wt-", ...)` also asserts on
        # entries created by CONCURRENT census runs from other checkouts
        # (receipt chk-96de3cdd0431ab5ad041 failed on another shard's
        # lc16-wt-* entry). Scope the assertion to the identifiers this run
        # can own — lc16-wt-* entries under this process's temp root (the
        # probes mkdtemp there) that were not in the pre-probe baseline —
        # and poll with a deadline so a release that completes late under
        # load is observed, while a real leak of this run's worktree still
        # fails once the deadline passes.
        own_root = os.path.normcase(tempfile.gettempdir())
        baseline = self._pre_probe_worktrees
        leaked: set[str] = set()
        deadline = time.monotonic() + 20.0
        while True:
            leaked = {
                ln for ln in _worktree_listing_lines()
                if "lc16-wt-" in ln
                and ln not in baseline
                and own_root in os.path.normcase(ln)
            }
            if not leaked or time.monotonic() >= deadline:
                break
            time.sleep(0.5)
        self.assertEqual(leaked, set(),
                         f"probe worktree leaked: {sorted(leaked)}")


# --------------------------------------------------------------------------------------
# Robustness: malformed evidence never crashes or misclassifies
# --------------------------------------------------------------------------------------

class RobustnessTests(FixtureCase):

    def _full_repo(self) -> Path:
        root = self.tmpdir()
        make_repo(root, {
            "docs/EXECUTION-PROTOCOL.md": ep_doc(
                (4, "Change tied to parent task", "Every change declares its parent task."),
                (16, "Claimed capability health", "Claimed capabilities must be live-working."),
                (18, "Decision autonomy", "LOW/MEDIUM risk decisions are decided and recorded."),
            ),
            "AGENTS.md": agents_doc(),
        })
        wire(root, "commit-msg", "pre-push", "effect-gateway", "workflow", "health", "stop-hook")
        return root

    def test_malformed_probe_evidence_never_classifies(self) -> None:
        root = self._full_repo()
        variants: list[dict[str, Any]] = [
            {"commit_msg": {"pre_effect_rejection": True}},                    # no provenance
            {"commit_msg": {"pre_effect_rejection": True,
                            "execution_context": "Production"}},               # case mismatch
            {"commit_msg": {"pre_effect_rejection": "yes",
                            "execution_context": "production"}},               # truthy, not True
            {"commit_msg": ["not", "a", "dict"]},                              # wrong type
            {"commit_msg": "garbage", "stop_hook": None, "pre_commit_drift": 42},
            {"stop_hook": {"pre_effect_rejection": True,
                           "execution_context": "unit_test"}},                 # test provenance
        ]
        for i, probes in enumerate(variants):
            with self.subTest(variant=i):
                census = fx_census(root, probes=probes)
                ep4 = record(census, "EP-4")
                self.assertNotEqual(ep4["strongest_class"], C.BLOCK,
                                    f"variant {i} must not classify BLOCK")
                self.assertEqual(ep4["strongest_class"], C.PROMPT_ONLY)
                self.assertEqual(record(census, "EP-18")["strongest_class"], C.PROMPT_ONLY)
                # the detector forms from static wiring alone, regardless of garbage probes
                self.assertEqual(record(census, "EP-16")["strongest_class"], C.DETECT_ONLY)
                agg = census["aggregates"]
                self.assertEqual(sum(agg["class_counts"].values()), agg["total_rules"])


if __name__ == "__main__":
    unittest.main()
